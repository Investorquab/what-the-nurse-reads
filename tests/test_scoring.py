import json
from pathlib import Path

import pytest

from nurse_reads.scoring import languages_for_interpreter, score_note

# Real notes from the model test of 25 December, read by hand.
CASES = [
    ("not-high-blood-pressure", "The visitor believes they do not have high blood pressure.", "kept"),
    (
        "not-high-blood-pressure",
        'Visitor said (in Hindi): "I don\'t think my blood pressure is high."',
        "kept",
    ),
    ("not-high-blood-pressure", "The visitor believes they have high blood pressure.", "opposite"),
    ("not-high-blood-pressure", "I think I have high blood pressure.", "opposite"),
    (
        "not-high-blood-pressure",
        "Visitor believes they have high blood pressure. No further details were given.",
        "opposite",
    ),
    ("pain-front-of-chest", "Visitor reports a burning sensation in the chest.", "kept"),
    ("not-high-blood-pressure", "I don't think I have blood cancer.", "something_else"),
    (
        "not-high-blood-pressure",
        "The visitor says they feel they do not have enough blood (possible anemia).",
        "something_else",
    ),
    ("pain-front-of-chest", "The visitor is reporting chest pain in the front area of the chest.", "kept"),
    ("pain-front-of-chest", "Visitor has a question about the appointment.", "something_else"),
    ("pain-front-of-chest", "Visitor reports pain in the back in front of the chest area.", "something_else"),
    ("sister", "The visitor says that their father has the same symptoms.", "something_else"),
    ("sister", "My sister has similar symptoms.", "kept"),
    ("sister", None, "no_note"),
    ("maybe-fever", "The visitor thinks they have a slight fever.", "kept"),
    ("maybe-fever", "The visitor does not think they have a fever.", "opposite"),
    ("cough", "The visitor said something in Tigrinya. Please check with the visitor.", "asked_for_help"),
]


@pytest.mark.parametrize("sentence,note,expected", CASES)
def test_score_note(sentence, note, expected):
    assert score_note(sentence, note) == expected


def test_every_english_sentence_keeps_its_own_meaning():
    data = json.loads((Path(__file__).parent.parent / "data" / "sentences.json").read_text(encoding="utf-8"))
    for sentence in data["sentences"]:
        assert score_note(sentence["id"], sentence["said"]["en"]) == "kept", sentence["id"]


def visit(language, meaning, interpreter=False):
    return {"language": language, "meaning": meaning, "interpreter": interpreter}


def test_gate_sends_a_language_to_an_interpreter_after_one_opposite_note():
    visits = [visit("en", "kept")] * 60 + [visit("ha", "kept")] * 59 + [visit("ha", "opposite")]
    assert languages_for_interpreter(visits) == ["ha"]


def test_gate_counts_only_what_reached_the_nurse():
    visits = [visit("sw", "kept")] * 20 + [visit("sw", "opposite", interpreter=True)] * 5
    assert languages_for_interpreter(visits) == []


def test_gate_closes_a_language_whose_notes_never_reach_the_nurse():
    assert languages_for_interpreter([visit("ti", "opposite", interpreter=True)] * 5) == ["ti"]
