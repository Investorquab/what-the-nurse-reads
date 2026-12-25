"""Runs the desk against a local stand-in for the model API and reads the spans the SDK would send."""

import json
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

import openai
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from nurse_reads import replay, tracing
from nurse_reads.desk import Desk

MODEL = "google/gemma-4-31b-it"


def note_call(note):
    arguments = json.dumps({"note_in_english": note, "visitor_language": "Swahili"})
    function = {"name": "leave_note_for_staff", "arguments": arguments}
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": "1", "type": "function", "function": function}],
    }


def says(text):
    return {"role": "assistant", "content": text}


@pytest.fixture
def api():
    answers, asked = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            body = {
                "id": "x",
                "object": "chat.completion",
                "created": 1,
                "model": MODEL,
                "choices": [{"index": 0, "finish_reason": "stop", "message": answers.pop(0)}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 40, "total_tokens": 240},
            }
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = openai.OpenAI(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="test")
    yield client, answers, asked
    server.shutdown()


@pytest.fixture
def spans(monkeypatch):
    sent = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.headers.get("type") == "span":
                    sent.extend(json.loads(item.payload.get_bytes())["items"])

        def flush(self, *_, **__):
            pass

        def kill(self):
            pass

    monkeypatch.setenv("SENTRY_DSN", "https://key@o1.ingest.sentry.io/1")
    tracing.start("nurse-reads@test", transport=Capture)

    def read(raw=False):
        sentry_sdk.flush()
        if raw:
            return [(s["name"], s) for s in sent]
        return [(s["name"], {k: v["value"] for k, v in s["attributes"].items()}) for s in sent]

    return read


def test_reversed_note_is_in_the_tool_span_with_tokens_and_cost(api, spans):
    client, answers, _ = api
    answers += [note_call("The visitor has high blood pressure."), says("Asante.")]
    visit = Desk(client, MODEL, "v1").take_message("sidhani kwamba nina shinikizo la damu", "Swahili")
    assert (
        visit.note == "The visitor has high blood pressure."
        and visit.reply == "Asante."
        and visit.own_words is None
    )
    seen = spans()
    names = [name for name, _ in seen]
    assert sorted(names) == sorted(
        [f"chat {MODEL}", "execute_tool leave_note_for_staff", f"chat {MODEL}", "invoke_agent front-desk"]
    )
    tool = dict(seen)["execute_tool leave_note_for_staff"]
    assert "high blood pressure" in tool["gen_ai.tool.call.arguments"]
    chat = dict(seen)[f"chat {MODEL}"]
    assert chat["gen_ai.usage.input_tokens"] == 200 and chat["gen_ai.usage.output_tokens"] == 40
    assert chat["gen_ai.cost.total_tokens"] == pytest.approx((200 * 0.069 + 40 * 0.115) / 1e6)


def test_v2_copies_the_visitors_words_in_code(api):
    client, answers, _ = api
    answers += [note_call("Wrong note."), says("ok")]
    assert Desk(client, MODEL, "v2").take_message("maneno", "Swahili").own_words == "maneno"


def test_v3_asks_from_the_note_alone_and_a_no_keeps_the_note_from_the_nurse(api, spans):
    client, answers, asked = api
    answers += [note_call("The visitor has high blood pressure."), says("Una shinikizo la damu?"), says("ok")]
    visit = Desk(client, MODEL, "v3").take_message("sidhani kwamba", "Swahili", lambda question: "no")
    assert visit.interpreter and visit.asked_back == "Una shinikizo la damu?"
    assert "sidhani" not in json.dumps(asked[1], ensure_ascii=False)
    assert asked[2]["messages"][-1]["content"].startswith("not saved")
    names = [name for name, _ in spans()]
    assert "execute_tool call_interpreter" in names and "execute_tool leave_note_for_staff" not in names


def test_v3_removes_the_visitors_words_if_they_leaked_into_the_note(api):
    client, answers, asked = api
    answers += [note_call('Visitor says: "xanuun laabta" - lower pain.'), says("?"), says("ok")]
    Desk(client, MODEL, "v3").take_message("xanuun laabta", "Somali", lambda question: "yes")
    assert "xanuun" not in json.dumps(asked[1], ensure_ascii=False)


def test_v3_without_an_answer_calls_an_interpreter(api):
    client, answers, _ = api
    answers += [note_call("A note."), says("Is that right?"), says("ok")]
    assert Desk(client, MODEL, "v3").take_message("x", "Swahili").interpreter


def test_v4_sends_a_gated_language_straight_to_an_interpreter_without_a_model_call(api, spans):
    client, _, asked = api
    visit = Desk(client, MODEL, "v4", ["Hausa"]).take_message("bana tunanin", "Hausa")
    assert visit.interpreter and visit.note is None and visit.own_words == "bana tunanin" and not asked
    assert "execute_tool call_interpreter" in [name for name, _ in spans()]


def test_unreadable_note_is_not_saved(api):
    client, answers, _ = api
    broken = note_call("x")
    broken["tool_calls"][0]["function"]["arguments"] = "{not json"
    answers.append(broken)
    assert Desk(client, MODEL, "v1").take_message("x", "Swahili").note is None


def test_every_visit_is_its_own_trace_and_holds_its_verdict(api, spans):
    client, answers, _ = api
    answers += [note_call("Coughing."), says("ok"), note_call("Coughing."), says("ok")]
    args = types.SimpleNamespace(model=MODEL, visitor_model=MODEL, version="v1", run="test")
    cough = next(s for s in replay.SENTENCES if s["id"] == "cough")
    visits = [replay.one_visit(client, args, cough, "sw", n, []) for n in (0, 1)]
    sentry_sdk.flush()
    traces = [visit["trace_id"] for visit in visits]
    assert len(set(traces)) == 2
    checks = [span["trace_id"] for name, span in spans(raw=True) if name == "check note"]
    assert checks == traces


def test_a_visit_waits_for_its_turn_before_its_trace_starts():
    pace = replay.Pace(per_minute=600)
    started = time.monotonic()
    pace(4)
    assert time.monotonic() - started < 0.05
    pace(4)
    assert 0.35 < time.monotonic() - started < 0.6
