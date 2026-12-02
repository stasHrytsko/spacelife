"""Booking agent: system prompt + knowledge base + 6 tools, manual tool-use loop on the Messages API."""
from __future__ import annotations

import json
import os
from pathlib import Path

import anthropic

from .clock import FIXED_NOW, now_text, today_text
from .mis import MIS
from .tokens import breakdown, chars, static_profile
from .tools import TOOLS

ROOT = Path(__file__).resolve().parent.parent
MAX_TOOL_ROUNDS = 8  # per patient message


def load_kb(docs: dict[str, str] | None = None) -> str:
    """KB text: the repo kb/*.md by default, or the given {name: text} (e.g. docs fetched from Drive)."""
    if docs is None:
        docs = {p.name: p.read_text() for p in sorted((ROOT / "kb").glob("*.md"))}
    return "\n\n".join(docs[k].strip() for k in sorted(docs))


def load_system_prompt(version: str, kb_docs: dict[str, str] | None = None, now=None) -> str:
    """`now` (naive Kyiv datetime) defaults to the fixed eval clock; the web demo passes the real time."""
    now = now or FIXED_NOW
    tpl = (ROOT / "agent" / "prompts" / f"system_{version}.md").read_text()
    return tpl.replace("{today}", today_text(now)).replace("{now}", now_text(now)).replace("{kb}", load_kb(kb_docs))


class BookingAgent:
    def __init__(self, model: str, prompt_version: str = "v1", mis: MIS | None = None,
                 effort: str | None = None, client: anthropic.Anthropic | None = None,
                 extra_system: str = "", kb_docs: dict[str, str] | None = None, now=None):
        self.model = model
        self.prompt_version = prompt_version
        self.system = load_system_prompt(prompt_version, kb_docs, now) + (("\n\n" + extra_system) if extra_system else "")
        self.role_text = self.system.replace(load_kb(kb_docs), "", 1)  # prompt without the knowledge base
        self.mis = mis or MIS()
        self.effort = effort or None
        self.client = client or anthropic.Anthropic(max_retries=4)
        self.messages: list = []
        self.transcript: list[dict] = []  # human-readable log for judge and reports
        self.handoffs: list[dict] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0,
                      "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        self.api_calls = 0
        self.calls: list[dict] = []  # per API call: usage + what was sent/returned, for the token breakdown

    def _create(self):
        kwargs = dict(
            model=self.model,
            max_tokens=4096,
            system=self.system,
            tools=TOOLS,
            messages=self.messages,
            cache_control={"type": "ephemeral"},  # caches system prompt + KB + tools across turns
        )
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        return self.client.messages.create(**kwargs)

    def _add_usage(self, u) -> None:
        for k in self.usage:
            self.usage[k] += getattr(u, k, 0) or 0
        self.api_calls += 1

    def token_breakdown(self) -> dict:
        """Where this turn's tokens went (see agent/tokens.py)."""
        prof = static_profile(self.client, self.model, self.role_text, self.system, TOOLS)
        return breakdown(prof, self.calls)

    def _run_tool(self, name: str, args: dict) -> dict:
        if name == "handoff_to_human":
            self.handoffs.append(args)
            return {"ok": True, "ticket_id": f"H-{len(self.handoffs):03d}",
                    "message": "Operator notified; they will continue this conversation."}
        if name in ("find_slots", "find_patient", "find_bookings", "book", "cancel"):
            return self.mis.call(name, args)
        return {"ok": False, "error": "UNKNOWN_TOOL"}

    def send(self, user_text: str) -> str:
        """Send one patient message, run tools until the model answers, return the reply text."""
        turn_start = len(self.messages)
        self.messages.append({"role": "user", "content": user_text})
        self.transcript.append({"role": "patient", "text": user_text})
        for _ in range(MAX_TOOL_ROUNDS):
            resp = self._create()
            self._add_usage(resp.usage)
            blocks = [b.model_dump(mode="json", exclude_none=True) if hasattr(b, "model_dump") else b for b in resp.content]
            g = lambda b, k, d="": b.get(k, d) if isinstance(b, dict) else getattr(b, k, d)  # noqa: E731
            self.calls.append({
                "usage": {k: getattr(resp.usage, k, 0) or 0 for k in self.usage},
                "history_chars": chars(self.messages[:turn_start]),
                "turn_chars": chars(self.messages[turn_start:]),
                "out_text_chars": sum(len(g(b, "text") or "") for b in blocks if g(b, "type") == "text"),
                "out_tool_chars": sum(len(g(b, "name")) + len(json.dumps(g(b, "input", {}) or {}, ensure_ascii=False, default=str))
                                      for b in blocks if g(b, "type") == "tool_use"),
                "out_tool_n": sum(1 for b in blocks if g(b, "type") == "tool_use"),
                "out_thinking_n": sum(1 for b in blocks if g(b, "type") in ("thinking", "redacted_thinking")),
            })
            # Append the full content (incl. thinking blocks, unchanged) so the conversation stays valid.
            # Stored as plain dicts so a stateless web backend can round-trip it as JSON.
            self.messages.append({"role": "assistant", "content": blocks})

            if resp.stop_reason == "refusal":
                self.transcript.append({"role": "assistant", "text": "[model refusal]"})
                return "[model refusal]"

            tool_uses = [b for b in resp.content if b.type == "tool_use"]
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            if not tool_uses:
                self.transcript.append({"role": "assistant", "text": text})
                return text

            results = []
            for tu in tool_uses:
                out = self._run_tool(tu.name, dict(tu.input))
                self.transcript.append({"role": "tool", "name": tu.name, "args": dict(tu.input), "result": out})
                results.append({"type": "tool_result", "tool_use_id": tu.id,
                                "content": json.dumps(out, ensure_ascii=False),
                                "is_error": not out.get("ok", False)})
            self.messages.append({"role": "user", "content": results})
        msg = "[stopped: too many tool rounds]"
        self.transcript.append({"role": "assistant", "text": msg})
        return msg
