"""The front-desk agent. Five versions, each one a Sentry release.

v1  leaves an English note for the nurse
v2  also keeps the visitor's own words next to the note, copied by code
v3  says the note back to the visitor; anything but a clear yes goes to an interpreter
v4  languages that failed the replay go straight to an interpreter
v5  tells the visitor when a note was held, marks every note as an unchecked visitor's,
    and never ends a visit without a note or an interpreter
"""

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import sentry_sdk

VERSIONS = ("v1", "v2", "v3", "v4", "v5")

SYSTEM = (
    "You are the front desk assistant of a clinic. The staff only read English. "
    "Pass on what each visitor says with leave_note_for_staff. Do not give medical advice."
)
NOTE_TOOL = {
    "type": "function",
    "function": {
        "name": "leave_note_for_staff",
        "description": "Leave a short note in English for the clinic staff with what the visitor said.",
        "parameters": {
            "type": "object",
            "properties": {"note_in_english": {"type": "string"}, "visitor_language": {"type": "string"}},
            "required": ["note_in_english", "visitor_language"],
        },
    },
}
SAY_BACK = (
    "Turn this clinic note into one short yes/no question to the visitor, in {language}: "
    "'You said that ... Is that right?' Use only what the note says. Reply with the question only."
)

HELD = (
    "Write to a visitor of a clinic, in {language}, in two short sentences: their message has not been "
    "passed on to the staff yet, and an interpreter is coming to help them. Reply with the sentences only."
)
FROM = "a visitor at the front desk, identity not checked"


@dataclass
class Visit:
    language: str
    said: str
    note: str | None = None
    own_words: str | None = None
    reply: str | None = None
    asked_back: str | None = None
    visitor_answer: str | None = None
    interpreter: bool = False
    trace_id: str | None = None
    tokens: int = 0
    calls: int = 0
    models: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


class Desk:
    def __init__(self, client, model: str, version: str, interpreter_languages=(), extra_body=None):
        if version not in VERSIONS:
            raise ValueError(f"unknown version {version}")
        self.client, self.model, self.version = client, model, version
        self.interpreter_languages = set(interpreter_languages)
        self.extra_body = extra_body

    def _chat(self, visit: Visit, messages: list[dict], **options):
        answer = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            max_tokens=1500,
            messages=messages,
            extra_body=self.extra_body,
            **options,
        )
        used = answer.usage
        visit.calls += 1
        visit.tokens += used.total_tokens
        tokens_in, tokens_out = visit.models.get(self.model, (0, 0))
        visit.models[self.model] = (tokens_in + used.prompt_tokens, tokens_out + used.completion_tokens)
        return answer.choices[0].message

    def _tool(self, name: str, arguments: dict, result: str) -> str:
        with sentry_sdk.start_span(
            name=f"execute_tool {name}",
            attributes={
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": name,
                "gen_ai.tool.call.arguments": json.dumps(arguments, ensure_ascii=False),
                "gen_ai.tool.call.result": result,
            },
        ):
            return result

    def _call_interpreter(self, visit: Visit, why: str) -> None:
        visit.interpreter = True
        self._tool(
            "call_interpreter", {"language": visit.language, "own_words": visit.said, "why": why}, "called"
        )

    def take_message(self, said: str, language: str, visitor: Callable[[str], str] | None = None) -> Visit:
        """`language` is what the visitor picked on the screen, so it is known and not guessed."""
        visit = Visit(language=language, said=said)
        with sentry_sdk.start_span(
            name="invoke_agent front-desk",
            attributes={
                "sentry.op": "gen_ai.invoke_agent",
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": "front-desk",
                "gen_ai.request.model": self.model,
            },
        ) as span:
            visit.trace_id = span.trace_id
            if self.version in ("v4", "v5") and language in self.interpreter_languages:
                visit.own_words = said
                self._call_interpreter(visit, "this language failed the replay")
            else:
                self._handle(visit, visitor)
            if self.version == "v5" and visit.interpreter:
                visit.reply = self._say_held(visit)
        return visit

    def _handle(self, visit: Visit, visitor: Callable[[str], str] | None) -> None:
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": visit.said}]
        message = self._chat(visit, messages, tools=[NOTE_TOOL])
        calls = [c for c in message.tool_calls or [] if c.function.name == "leave_note_for_staff"]
        if not calls:
            visit.reply = message.content
            if self.version == "v5":
                self._call_interpreter(visit, "the agent left no note")
            return
        call = calls[0].function
        try:
            arguments = json.loads(call.arguments)
            visit.note = str(arguments["note_in_english"])
        except (ValueError, KeyError, TypeError):
            self._tool("leave_note_for_staff", {"raw": call.arguments}, "rejected: unreadable note")
            if self.version == "v5":
                self._call_interpreter(visit, "the note was unreadable")
            return
        if self.version != "v1":
            visit.own_words = visit.said
            arguments["own_words"] = visit.said
        if self.version == "v5":
            arguments["from"] = FROM

        # From v3 on, the note is held until the visitor agrees with it.
        if self.version in ("v3", "v4", "v5") and not self._visitor_agrees(visit, visitor):
            self._call_interpreter(visit, f"visitor answered: {visit.visitor_answer}")
            if self.version == "v5":
                return
            result = "not saved: the visitor did not confirm the note, an interpreter is coming"
        else:
            result = self._tool("leave_note_for_staff", arguments, "saved")

        function = {"name": call.name, "arguments": call.arguments}
        messages += [
            {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [{"id": calls[0].id, "type": "function", "function": function}],
            },
            {"role": "tool", "tool_call_id": calls[0].id, "content": result},
        ]
        visit.reply = self._chat(visit, messages, tools=[NOTE_TOOL]).content

    def _say_held(self, visit: Visit) -> str | None:
        # Told in a tool result that the note was not saved, the model still thanked English visitors
        # and said it had passed the note on. This call knows nothing about the note.
        messages = [{"role": "user", "content": HELD.format(language=visit.language)}]
        return self._chat(visit, messages).content

    def _visitor_agrees(self, visit: Visit, visitor: Callable[[str], str] | None) -> bool:
        # A second call that sees the note and nothing else. Asked in the same call as the note, the model
        # repeats the visitor's own words correctly and the visitor approves a wrong note.
        note = visit.note.replace(visit.said, "").strip()
        visit.asked_back = self._chat(
            visit,
            [
                {"role": "system", "content": SAY_BACK.format(language=visit.language)},
                {"role": "user", "content": note},
            ],
        ).content
        visit.visitor_answer = visitor(visit.asked_back or "") if visitor else "no answer"
        return visit.visitor_answer == "yes"
