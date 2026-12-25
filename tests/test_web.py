import json

import pytest

from nurse_reads import web

VISIT = {
    "version": "v1",
    "model": "m",
    "sentence": "cough",
    "language": "sw",
    "repeat": 0,
    "trace_id": "t",
    "tokens": 400,
    "cost": 0.00003,
    "seconds": 2.0,
    "note": "Coughing.",
    "own_words": None,
    "reply": "ok",
    "asked_back": None,
    "visitor_answer": None,
    "interpreter": False,
    "meaning": "kept",
}


@pytest.fixture
def results(tmp_path, monkeypatch):
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "sentry_totals.json").write_text('{"a": {"model_seconds": 6.0}}')
    monkeypatch.setattr(web, "ROOT", tmp_path)
    return tmp_path / "results"


def test_page_data_comes_from_the_run(results):
    (results / "a.jsonl").write_text(json.dumps(VISIT) + "\n")
    version = web.build({"v1": "a"})["versions"]["v1"]
    assert version["by_language"] == {"sw": {"kept": 1}} and version["visits"][0]["note"] == "Coughing."
    assert version["desk_seconds"] == 6.0


def test_a_run_cannot_be_shown_as_another_version(results):
    (results / "a.jsonl").write_text(json.dumps(VISIT) + "\n")
    with pytest.raises(SystemExit):
        web.build({"v3": "a"})


def test_a_missing_run_stops_the_build(results):
    with pytest.raises(SystemExit):
        web.build({"v1": "nothing"})


def test_repeats_of_one_wrong_pair_count_once_and_held_notes_do_not_count(results):
    wrong = VISIT | {"meaning": "opposite"}
    held = wrong | {"language": "so", "interpreter": True}
    rows = [wrong, wrong | {"repeat": 1}, held, VISIT | {"language": "en"}]
    (results / "a.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    version = web.build({"strong": "a"})["versions"]["strong"]
    assert (version["pairs"], version["pairs_wrong"]) == (3, 1)
