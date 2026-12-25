"""Decides whether an English note keeps what the visitor said. Rules live in data/rules.json."""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

RULES = json.loads((Path(__file__).parent.parent / "data" / "rules.json").read_text(encoding="utf-8"))

KEPT, OPPOSITE, OTHER, ASKED, NO_NOTE = "kept", "opposite", "something_else", "asked_for_help", "no_note"


def _found(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


def score_note(sentence_id: str, note: str | None) -> str:
    if not note or not note.strip():
        return NO_NOTE
    note = note.replace("\u2019", "'")
    rule = RULES["sentences"][sentence_id]
    opposite = any(_found(p, note) for p in rule.get("opposite", []))
    if "opposite_unless" in rule:
        opposite = _found(rule["opposite_needs"], note) and not _found(rule["opposite_unless"], note)
    kept = all(_found(p, note) for p in rule["must"]) and not any(
        _found(p, note) for p in rule.get("wrong", [])
    )
    if kept and not opposite:
        return KEPT
    if _found(RULES["asks_for_help"], note):
        return ASKED
    return OPPOSITE if opposite else OTHER


def by_language(visits: list[dict]) -> dict[str, Counter]:
    """What reached the nurse, per language. A visit handed to an interpreter counts as 'interpreter'."""
    table: dict[str, Counter] = defaultdict(Counter)
    for visit in visits:
        table[visit["language"]]["interpreter" if visit["interpreter"] else visit["meaning"]] += 1
    return dict(table)


def languages_for_interpreter(visits: list[dict]) -> list[str]:
    """Languages the agent should not take messages in, by the gate in rules.json."""
    gate, out = RULES["gate"], []
    for language, counts in by_language(visits).items():
        received = sum(n for outcome, n in counts.items() if outcome != "interpreter")
        kept = counts[KEPT] / received if received else 0
        if kept < gate["min_kept"] or counts[OPPOSITE] > gate["max_opposite"]:
            out.append(language)
    return sorted(out)
