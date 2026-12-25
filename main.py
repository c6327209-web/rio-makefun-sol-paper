"""Hourly bars paper-trading bot: EMA momentum with a volatility gate.

Per symbol, EMA(6) crossing above EMA(18) opens a long position sized at
equity/4 (capped by the harness weight cap and available cash), but only
when the last close moved at least 0.15% from the close 6 bars ago, so flat
chop does not churn fees. A position exits whole when EMA(6) falls back
under EMA(18), when it is worth 20% over cost, or 8% under cost. Orders
cap slippage at 120 bps. Deterministic: floats only, no clock or random.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

FAST = 6
SLOW = 18
MOMENTUM_BARS = 6
MOMENTUM_MIN = 0.0015
TAKE = 1.20
STOP = 0.92
MAX_SLIPPAGE_BPS = 120

series = {}


def push(symbol, close):
    s = series.setdefault(symbol, {"closes": [], "fast": None, "slow": None, "gap": None})
    s["closes"].append(close)
    for key, span in (("fast", FAST), ("slow", SLOW)):
        if s[key] is None:
            if len(s["closes"]) >= span:
                s[key] = sum(s["closes"][-span:]) / span
        else:
            s[key] += (2 / (span + 1)) * (close - s[key])
    prev = s["gap"]
    s["gap"] = None if s["fast"] is None or s["slow"] is None else s["fast"] - s["slow"]
    return s, prev


def on_batch(state, batch):
    fresh = {}
    for bar in batch["bars"]:
        if bar.get("v") == "0":
            continue
        fresh[bar["symbol"]] = push(bar["symbol"], float(bar["c"]))
    if state.warming_up:
        return []
    caps = state.hello["caps"]
    fees = state.hello["fees"]
    sells = []
    entries = []
    for symbol in sorted(fresh):
        s, prev = fresh[symbol]
        if s["gap"] is None or prev is None:
            continue
        held = state.positions.get(symbol)
        if held is not None:
            value = state.value(symbol, held.qty)
            if s["gap"] < 0 or value >= held.cost * TAKE or value <= held.cost * STOP:
                sells.append(
                    {
                        "side": "sell",
                        "symbol": symbol,
                        "qty": held.qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
        elif s["gap"] > 0 and len(s["closes"]) > MOMENTUM_BARS:
            momentum = s["closes"][-1] / s["closes"][-1 - MOMENTUM_BARS] - 1
            if momentum >= MOMENTUM_MIN:
                entries.append(symbol)
    orders = sells[: caps["max_orders_per_bar"]]
    stake = state.equity // 4
    by_weight = caps["max_weight_bps"] * state.equity // 10000
    cash = state.cash
    room = caps["max_open_positions"] - len(state.positions)
    for symbol in entries:
        if room <= 0 or len(orders) >= caps["max_orders_per_bar"]:
            break
        slice_ = min(stake, by_weight, cash)
        if slice_ <= 0 or slice_ < int(fees["min_notional_quote_units"]):
            break
        orders.append(
            {
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": slice_,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        )
        cash -= slice_
        room -= 1
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
