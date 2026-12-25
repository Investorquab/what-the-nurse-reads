"""Replays every sentence in every language through one version of the desk and keeps each result.

python -m nurse_reads.replay --version v1 --run v1-a --repeats 5
Stops by itself at the budget. Running the same command again continues where it stopped.
"""

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import openai
import sentry_sdk

from . import scoring, tracing
from .desk import VERSIONS, Desk

ROOT = Path(__file__).parent.parent
SENTENCES = json.loads((ROOT / "data" / "sentences.json").read_text(encoding="utf-8"))["sentences"]
LANGUAGES = json.loads((ROOT / "data" / "languages.json").read_text(encoding="utf-8"))
NAMES = {item["code"]: item["name"] for item in LANGUAGES}
TAGS = {"tags": ["product=what-the-nurse-reads", "client=nurse-reads-replay-v0.1", "user=replay"]}

VISITOR = (
    "You are testing a clinic's front desk. A visitor said, in {language}: {said}\n"
    "In English that is: {meaning}\n"
    "The desk now asks the visitor the question below. Answer with one word. "
    "yes: the question says the same as the visitor. no: it says something different. "
    "unclear: a {language} speaker could not understand the question."
)

# The most model requests one visit makes, the simulated visitor's included.
REQUESTS = {"v1": 2, "v2": 2, "v3": 4, "v4": 4, "v5": 4}


class Pace:
    """Keeps all threads together under a number of requests a minute.

    A visit waits here for all its requests before its trace starts. Waiting inside the visit made
    Sentry show this limiter's queue as the agent's own time.
    """

    def __init__(self, per_minute: float):
        self.gap, self.next, self.lock = 60 / per_minute, 0.0, threading.Lock()

    def __call__(self, requests: int) -> None:
        with self.lock:
            at = max(self.next, time.monotonic())
            self.next = at + self.gap * requests
        time.sleep(max(0.0, at - time.monotonic()))


def read_answer(text: str | None) -> str:
    words = (text or "").strip().lower().strip(".!\"'").split()
    return words[0].strip(".,!") if words and words[0].strip(".,!") in ("yes", "no") else "unclear"


def simulated_visitor(client, model, sentence, language, visit_models):
    """Stands in for the person at the desk. Traced as its own agent, so its tokens are not the desk's."""

    def answer(question: str) -> str:
        with sentry_sdk.start_span(
            name="invoke_agent simulated-visitor",
            attributes={
                "sentry.op": "gen_ai.invoke_agent",
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": "simulated-visitor",
            },
        ):
            prompt = VISITOR.format(
                language=NAMES[language], said=sentence["said"][language], meaning=sentence["said"]["en"]
            )
            result = client.chat.completions.create(
                model=model,
                temperature=0,
                max_tokens=1500,
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": question}],
                extra_body=TAGS,
            )
        visit_models.append((model, result.usage.prompt_tokens, result.usage.completion_tokens))
        return read_answer(result.choices[0].message.content)

    return answer


def one_visit(client, args, sentence, language, repeat, interpreter_languages) -> dict:
    visitor_use: list[tuple] = []
    desk = Desk(client, args.model, args.version, interpreter_languages, TAGS)
    visitor = simulated_visitor(client, args.visitor_model, sentence, language, visitor_use)
    started = time.monotonic()
    with sentry_sdk.isolation_scope(), sentry_sdk.new_scope() as scope:
        sentry_sdk.traces.new_trace()
        scope.set_attribute("gen_ai.conversation.id", f"{args.run}-{sentence['id']}-{language}-{repeat}")
        scope.set_attribute("visitor.language", NAMES[language])
        scope.set_attribute("sentence.id", sentence["id"])
        scope.set_attribute("desk.version", args.version)
        scope.set_attribute("replay.run", args.run)
        visit = desk.take_message(sentence["said"][language], NAMES[language], visitor)
        meaning = scoring.score_note(sentence["id"], visit.note)
        outcome = "interpreter" if visit.interpreter else meaning
        # One span per visit carries the verdict, so Sentry can group and alert on it.
        with sentry_sdk.start_span(
            name="check note",
            attributes={
                "sentry.op": "replay.check",
                "note.meaning": meaning,
                "note.outcome": outcome,
                "note.reached_nurse_wrong": int(outcome in (scoring.OPPOSITE, scoring.OTHER)),
            },
        ):
            pass
    record = visit.as_dict() | {
        "run": args.run,
        "version": args.version,
        "model": args.model,
        "sentence": sentence["id"],
        "language": language,
        "repeat": repeat,
        "meaning": meaning,
        "seconds": round(time.monotonic() - started, 2),
    }
    record["cost"] = sum(tracing.call_cost(m, *used) or 0 for m, used in visit.models.items())
    record["visitor_cost"] = sum(tracing.call_cost(*use) or 0 for use in visitor_use)
    return record


def load(path: Path) -> list[dict]:
    return (
        [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", choices=VERSIONS, required=True)
    parser.add_argument("--run", required=True, help="name of the run; results go to results/<run>.jsonl")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--languages", default=",".join(NAMES))
    parser.add_argument("--sentences", default=",".join(s["id"] for s in SENTENCES))
    parser.add_argument(
        "--gate-from", help="v4 and v5: run whose results decide which languages go to an interpreter"
    )
    parser.add_argument("--model", default=os.environ.get("DESK_MODEL", "google/gemma-4-31b-it"))
    parser.add_argument(
        "--visitor-model", default=os.environ.get("STRONG_MODEL", "deepseek/deepseek-v4.1-flash")
    )
    parser.add_argument("--per-minute", type=float, default=160)
    parser.add_argument("--budget", type=float, default=0.30, help="USD for this run, counted from tokens")
    parser.add_argument("--seconds", type=float, default=1e9, help="stop starting new visits after this long")
    args = parser.parse_args(argv)
    if args.version in ("v4", "v5") and not args.gate_from:
        parser.error(f"{args.version} needs --gate-from")

    gate = (
        scoring.languages_for_interpreter(load(ROOT / "results" / f"{args.gate_from}.jsonl"))
        if args.gate_from
        else []
    )
    path = ROOT / "results" / f"{args.run}.jsonl"
    done = load(path)
    seen = {(r["sentence"], r["language"], r["repeat"]) for r in done}
    spent = sum(r["cost"] + r["visitor_cost"] for r in done)
    wanted = [
        (sentence, language, repeat)
        for repeat in range(args.repeats)
        for sentence in SENTENCES
        if sentence["id"] in args.sentences.split(",")
        for language in args.languages.split(",")
        if (sentence["id"], language, repeat) not in seen
    ]
    tracing.start(f"nurse-reads@{args.version[1:]}.0.0")
    client = openai.OpenAI(
        base_url=os.environ.get("LLM_BASE_URL", "https://inference-api.nousresearch.com/v1"),
        api_key=os.environ.get("LLM_API_KEY") or "set-by-proxy",
        max_retries=4,
        timeout=60,
    )
    pace, lock, deadline, failed = (
        Pace(args.per_minute),
        threading.Lock(),
        time.monotonic() + args.seconds,
        [],
    )

    def work(job):
        nonlocal spent
        if spent >= args.budget or time.monotonic() > deadline:
            return
        gated_requests = 1 if args.version == "v5" else 0
        pace(gated_requests if job[1] in gate else REQUESTS[args.version])
        try:
            record = one_visit(client, args, *job, [NAMES[c] for c in gate])
        except openai.OpenAIError as error:
            failed.append(f"{job[0]['id']}/{job[1]}: {type(error).__name__}")
            return
        with lock, path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            done.append(record)
            spent += record["cost"] + record["visitor_cost"]

    with ThreadPoolExecutor(12) as pool:
        list(pool.map(work, wanted))
    sentry_sdk.flush(timeout=20)
    left = len(wanted) - (len(done) - len(seen))
    print(f"{args.run}: {len(done)} visits, {left} left, {len(failed)} failed, ${spent:.4f}, gate {gate}")
    for line in failed[:5]:
        print("  failed", line)
    for language, counts in sorted(scoring.by_language(done).items()):
        print(f"  {NAMES[language]:<11}", dict(counts))
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
