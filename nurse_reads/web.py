"""Turns replay results into web/data.json.

python -m nurse_reads.web v1=v1-b v2=v2-b v3=v3-b v4=v4-b strong=v1-strong-b

"strong" is version 1 again on the stronger model. The desk's own model time comes from the spans in
Sentry (results/sentry_totals.json), because a visit's clock also runs while the visitor answers.
"""

import json
import sys

from . import scoring
from .replay import LANGUAGES, ROOT, SENTENCES, load

FIELDS = ("repeat", "note", "own_words", "reply", "asked_back", "visitor_answer", "interpreter", "meaning")


DOUBTS = json.loads((ROOT / "data" / "source_doubts.json").read_text(encoding="utf-8"))


def reached_wrong(visit: dict) -> bool:
    return not visit["interpreter"] and visit["meaning"] in (scoring.OPPOSITE, scoring.OTHER)


def build(runs: dict[str, str]) -> dict:
    totals = json.loads((ROOT / "results" / "sentry_totals.json").read_text(encoding="utf-8"))
    versions = {}
    for version, run in runs.items():
        visits = load(ROOT / "results" / f"{run}.jsonl")
        if not visits:
            raise SystemExit(f"no results for {run}")
        if {v["version"] for v in visits} != {"v1" if version == "strong" else version}:
            raise SystemExit(f"{run} is not a {version} run")
        versions[version] = {
            "run": run,
            "model": visits[0]["model"],
            "visits": [
                {"s": v["sentence"], "l": v["language"], "trace": v["trace_id"], "tokens": v["tokens"]}
                | {field: v[field] for field in FIELDS}
                for v in sorted(visits, key=lambda v: (v["sentence"], v["language"], v["repeat"]))
            ],
            "pairs": len({(v["sentence"], v["language"]) for v in visits}),
            "pairs_wrong": len({(v["sentence"], v["language"]) for v in visits if reached_wrong(v)}),
            "by_language": {language: dict(c) for language, c in scoring.by_language(visits).items()},
            "cost_per_visit": sum(v["cost"] for v in visits) / len(visits),
            "desk_seconds": totals[run]["model_seconds"] / len(visits),
        }
    return {"languages": LANGUAGES, "sentences": SENTENCES, "doubts": DOUBTS, "versions": versions}


if __name__ == "__main__":
    chosen = dict(argument.split("=", 1) for argument in sys.argv[1:])
    if not chosen:
        raise SystemExit(__doc__)
    text = json.dumps(build(chosen), ensure_ascii=False, separators=(",", ":"))
    (ROOT / "web" / "data.json").write_text(text, encoding="utf-8")
    print(f"web/data.json {len(text) // 1024} KB, versions {', '.join(chosen)}")
