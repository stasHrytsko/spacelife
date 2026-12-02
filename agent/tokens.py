"""Where the tokens of a turn go.

The API reports only totals per request. Exact: the static part of every request (role prompt, knowledge base,
tool schemas), measured once per process with the free count_tokens endpoint, and the cache split. Estimated
(by text length, marked ≈ on the page): how the rest of the input splits between earlier turns and this turn's
tool calls/results, and how the output splits between the reply, tool calls and the model's thinking.
"""
from __future__ import annotations

import hashlib
import json
import threading

_lock = threading.Lock()
_profiles: dict[str, dict] = {}
CHARS_PER_TOKEN = 3.0  # rough for mixed Ukrainian/English text; used only for the ≈ parts


def _count(client, model: str, system: str, tools: list | None) -> int:
    kw = dict(model=model, system=system, messages=[{"role": "user", "content": "x"}])
    if tools:
        kw["tools"] = tools
    return client.messages.count_tokens(**kw).input_tokens


def static_profile(client, model: str, role: str, full_system: str, tools: list) -> dict:
    """Tokens of the role prompt, the knowledge base and the tool schemas (exact, cached per process)."""
    key = hashlib.sha1(f"{model}\0{full_system}\0{json.dumps(tools, sort_keys=True)}".encode()).hexdigest()
    with _lock:
        if key in _profiles:
            return _profiles[key]
    try:
        base = _count(client, model, ".", None)
        prof = {"role": _count(client, model, role, None) - base,
                "kb": _count(client, model, full_system, None) - _count(client, model, role, None),
                "tools": _count(client, model, ".", tools) - base,
                "exact": True}
    except Exception:  # noqa: BLE001 - no counting endpoint: estimate from length instead
        est = lambda s: round(len(s) / CHARS_PER_TOKEN)
        prof = {"role": est(role), "kb": est(full_system) - est(role), "tools": est(json.dumps(tools)), "exact": False}
    with _lock:
        _profiles[key] = prof
    return prof


def chars(obj) -> int:
    """Text length of message content (thinking signatures and ids are not text the model reads)."""
    if isinstance(obj, str):
        return len(obj)
    if isinstance(obj, list):
        return sum(chars(x) for x in obj)
    if isinstance(obj, dict):
        t = obj.get("type")
        if t == "text":
            return len(obj.get("text", ""))
        if t == "thinking":
            return len(obj.get("thinking", ""))
        if t == "tool_use":
            return len(obj.get("name", "")) + len(json.dumps(obj.get("input", {}), ensure_ascii=False))
        if t == "tool_result":
            return chars(obj.get("content", ""))
        if "content" in obj:
            return chars(obj["content"])
    return 0


def breakdown(profile: dict, calls: list[dict]) -> dict:
    """Sum over the API calls of one turn. Each call re-sends the whole context, so static parts count per call."""
    static = profile["role"] + profile["kb"] + profile["tools"]
    out = {"calls": len(calls), "exact_static": profile["exact"],
           "in": {"role": 0, "kb": 0, "tools": 0, "history": 0, "turn": 0},
           "cache": {"read": 0, "write": 0, "fresh": 0},
           "out": {"reply": 0, "tool_calls": 0, "thinking": 0}}
    for c in calls:
        u = c["usage"]
        total_in = u["input_tokens"] + u["cache_read_input_tokens"] + u["cache_creation_input_tokens"]
        out["cache"]["read"] += u["cache_read_input_tokens"]
        out["cache"]["write"] += u["cache_creation_input_tokens"]
        out["cache"]["fresh"] += u["input_tokens"]
        s = min(static, total_in)
        k = s / static if static else 0
        out["in"]["role"] += round(profile["role"] * k)
        out["in"]["kb"] += round(profile["kb"] * k)
        out["in"]["tools"] += round(profile["tools"] * k)
        dyn = total_in - s
        h, t = c["history_chars"], c["turn_chars"]
        out["in"]["history"] += round(dyn * h / (h + t)) if h + t else 0
        out["in"]["turn"] += dyn - (round(dyn * h / (h + t)) if h + t else 0)

        o = u["output_tokens"]
        reply = min(o, round(c["out_text_chars"] / CHARS_PER_TOKEN))
        tools = min(o - reply, round(c["out_tool_chars"] / CHARS_PER_TOKEN) + 20 * c["out_tool_n"])
        rest = o - reply - tools  # estimation slack goes to thinking only if the model actually thought
        out["out"]["reply"] += reply + (0 if c["out_thinking_n"] else rest)
        out["out"]["tool_calls"] += tools
        out["out"]["thinking"] += rest if c["out_thinking_n"] else 0
    return out
