"""USD per 1M tokens. Anthropic first-party list prices (check https://claude.com/pricing before quoting).

cache_write = 1.25x input (5-minute cache), cache_read as listed.
"""
PRICES = {
    "claude-opus-5-5":   {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-haiku-5-5":  {"input": 0.10, "output": 0.50,  "cache_read": 0.01, "cache_write": 0.125},
}


def cost_usd(model: str, usage: dict) -> float:
    p = PRICES.get(model)
    if p is None:
        raise KeyError(f"No price for {model}; add it to agent/pricing.py")
    return (usage.get("input_tokens", 0) * p["input"]
            + usage.get("output_tokens", 0) * p["output"]
            + usage.get("cache_read_input_tokens", 0) * p["cache_read"]
            + usage.get("cache_creation_input_tokens", 0) * p["cache_write"]) / 1_000_000
