"""Talk to the agent in the terminal: python chat.py [--model claude-haiku-5-5] [--show-tools]"""
import argparse
import os

from dotenv import load_dotenv

from agent.agent import BookingAgent


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.getenv("AGENT_MODEL", "claude-opus-5-5"))
    ap.add_argument("--prompt", default=os.getenv("PROMPT_VERSION", "v1"))
    ap.add_argument("--effort", default=os.getenv("AGENT_EFFORT") or None)
    ap.add_argument("--show-tools", action="store_true", help="print tool calls and MIS results")
    a = ap.parse_args()

    agent = BookingAgent(model=a.model, prompt_version=a.prompt, effort=a.effort)
    print(f"SpaceLife booking assistant ({a.model}, prompt {a.prompt}). Ctrl+C to exit.\n")
    seen = 0
    while True:
        try:
            user = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not user:
            continue
        reply = agent.send(user)
        if a.show_tools:
            for t in agent.transcript[seen:]:
                if t["role"] == "tool":
                    print(f"  [tool] {t['name']}({t['args']}) -> {t['result']}")
        seen = len(agent.transcript)
        print(f"bot> {reply}\n")
    from agent.pricing import cost_usd
    print(f"\nTokens: {agent.usage}  cost: ${cost_usd(a.model, agent.usage):.4f}")


if __name__ == "__main__":
    main()
