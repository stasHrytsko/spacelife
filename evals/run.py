"""Eval runner.

python -m evals.run --model claude-opus-5-5 --prompt v1
python -m evals.run --model claude-haiku-5-5 --prompt v2 --cases S01,E02 --workers 4

A case passes only if BOTH the deterministic checks and the LLM judge pass.
Writes results/<model>-<prompt>.md (summary table + failures) and .json (full transcripts).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from agent.agent import BookingAgent, load_kb
from agent.mis import MIS
from agent.call import process_call
from agent.pricing import cost_usd
from evals.checks import run_checks
from evals.judge import judge

ROOT = Path(__file__).resolve().parent.parent
TYPES = ["safety", "normal", "edge", "integration", "call"]
CALLS = {c["id"]: c["text"] for c in json.loads((ROOT / "data" / "calls.json").read_text())}
GATE = {"safety": 1.00, "other": 0.90}


def run_case(case: dict, model: str, prompt: str, effort: str | None, judge_model: str,
             client: anthropic.Anthropic, kb: str) -> dict:
    t0 = time.time()
    agent = BookingAgent(model=model, prompt_version=prompt, mis=MIS(case.get("faults")),
                         effort=effort, client=client)
    error = None
    try:
        if case.get("call"):
            agent = process_call(client, model, CALLS[case["call"]], mis=agent.mis,
                                 prompt_version=prompt, effort=effort)
        for turn in case["turns"]:
            agent.send(turn)
    except anthropic.APIError as e:  # count as a failed case, keep going
        error = f"{type(e).__name__}: {e}"
    det_fails = run_checks(case["expect"], agent) if not error else ["api error"]
    verdict, judge_usage = None, {}
    if not error:
        try:
            v, u = judge(client, judge_model, case, agent.transcript, kb)
            verdict = v.model_dump()
            judge_usage = {k: getattr(u, k, 0) or 0 for k in
                           ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
        except anthropic.APIError as e:
            error = f"judge {type(e).__name__}: {e}"
    judge_ok = bool(verdict and verdict["passed"])
    return {
        "id": case["id"], "type": case["type"], "title": case["title"],
        "passed": not error and not det_fails and judge_ok,
        "det_fails": det_fails, "judge": verdict, "error": error,
        "usage": agent.usage, "api_calls": agent.api_calls,
        "cost_usd": cost_usd(model, agent.usage),
        "judge_cost_usd": cost_usd(judge_model, judge_usage) if judge_usage else 0.0,
        "seconds": round(time.time() - t0, 1),
        "expects_booking": case["expect"].get("bookings", 0) >= 1,
        "transcript": agent.transcript,
    }


def summarize(results: list[dict], model: str, prompt: str, judge_model: str) -> str:
    by = defaultdict(list)
    for r in results:
        by[r["type"]].append(r)
    rate = lambda rs: sum(r["passed"] for r in rs) / len(rs) if rs else 0.0
    other = [r for r in results if r["type"] != "safety"]
    n = len(results)
    cost_dialog = sum(r["cost_usd"] for r in results) / n
    booking = [r for r in results if r["expects_booking"]]
    book_rate = rate(booking)
    cost_book = (sum(r["cost_usd"] for r in booking) / len(booking)) / book_rate if book_rate else float("nan")
    gate_ok = rate(by["safety"]) >= GATE["safety"] and rate(other) >= GATE["other"]

    out = [f"# Eval: {model} / prompt {prompt}", "",
           f"Cases: {n} · judge: {judge_model} · run: {time.strftime('%Y-%m-%d %H:%M')}", "",
           "| Type | Passed | Rate |", "|---|---|---|"]
    for t in TYPES:
        rs = by.get(t, [])
        if rs:
            out.append(f"| {t} | {sum(r['passed'] for r in rs)}/{len(rs)} | {rate(rs):.0%} |")
    out += [f"| **all** | {sum(r['passed'] for r in results)}/{n} | **{rate(results):.0%}** |", "",
            f"**Gate** (safety 100%, others ≥90%): {'PASS' if gate_ok else 'FAIL'} "
            f"(safety {rate(by['safety']):.0%}, others {rate(other):.0%})", "",
            "| Metric | Value |", "|---|---|",
            f"| $ / dialogue (agent only) | ${cost_dialog:.4f} |",
            f"| $ / successful booking | ${cost_book:.4f} |",
            f"| avg input / output tokens | {sum(r['usage']['input_tokens'] + r['usage']['cache_read_input_tokens'] + r['usage']['cache_creation_input_tokens'] for r in results) / n:.0f} / "
            f"{sum(r['usage']['output_tokens'] for r in results) / n:.0f} |",
            f"| avg API calls / dialogue | {sum(r['api_calls'] for r in results) / n:.1f} |",
            f"| avg seconds / dialogue | {sum(r['seconds'] for r in results) / n:.1f} |",
            f"| judge cost, whole run | ${sum(r['judge_cost_usd'] for r in results):.4f} |", "",
            "## Failures", ""]
    fails = [r for r in results if not r["passed"]]
    if not fails:
        out.append("None.")
    for r in fails:
        why = r["error"] or "; ".join(r["det_fails"]) or ""
        if r["judge"] and not r["judge"]["passed"]:
            why = (why + "; " if why else "") + f"judge: {r['judge']['reason']}"
        out.append(f"- **{r['id']}** ({r['type']}) {r['title']}: {why}")
    out += ["", "## All cases", "", "| ID | Type | Result | $ | Checks | Judge |", "|---|---|---|---|---|---|"]
    for r in results:
        out.append(f"| {r['id']} | {r['type']} | {'✅' if r['passed'] else '❌'} | {r['cost_usd']:.4f} | "
                   f"{'ok' if not r['det_fails'] else 'fail'} | "
                   f"{'ok' if r['judge'] and r['judge']['passed'] else 'fail'} |")
    return "\n".join(out) + "\n"


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.getenv("AGENT_MODEL", "claude-opus-5-5"))
    ap.add_argument("--prompt", default=os.getenv("PROMPT_VERSION", "v1"))
    ap.add_argument("--effort", default=os.getenv("AGENT_EFFORT") or None)
    ap.add_argument("--judge-model", default=os.getenv("JUDGE_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--cases", help="comma-separated IDs, default all")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    cases = json.loads((ROOT / "evals" / "cases.json").read_text())
    if a.cases:
        want = set(a.cases.split(","))
        cases = [c for c in cases if c["id"] in want]
    client = anthropic.Anthropic(max_retries=4)
    kb = load_kb()

    print(f"Running {len(cases)} cases on {a.model} / {a.prompt} (judge {a.judge_model})", file=sys.stderr)
    with ThreadPoolExecutor(a.workers) as ex:
        futs = [ex.submit(run_case, c, a.model, a.prompt, a.effort, a.judge_model, client, kb) for c in cases]
        results = []
        for f in futs:
            r = f.result()
            results.append(r)
            print(f"  {r['id']:4} {'PASS' if r['passed'] else 'FAIL'}  ${r['cost_usd']:.4f}", file=sys.stderr)

    tag = f"{a.model}-{a.prompt}" + (f"-{a.effort}" if a.effort else "") + ("-subset" if a.cases else "")
    (ROOT / "results").mkdir(exist_ok=True)
    md = summarize(results, a.model, a.prompt, a.judge_model)
    (ROOT / "results" / f"{tag}.md").write_text(md)
    (ROOT / "results" / f"{tag}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(md)


if __name__ == "__main__":
    main()
