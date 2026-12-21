"""One trade a day, kept across restarts (Moonlight contract v0.2).

Marks the high and low of the first 15 minutes of regular trading hours, then takes at
most one trade a day on the first close outside that range.

Contract points used:
- ctx.state survives restarts (JSON-serializable, 64 KB max). Module-level variables do
  NOT: Moonlight reloads the file on restart. Warm-up bars rebuild indicators, but they
  can't tell the strategy "I already took my trade today". So the trading day, the
  opening range and "traded today" all live in ctx.state.
- Values in ctx.state are JSON types: the date is stored as text, numbers as numbers.
- The day is reset by comparing dates, not by ctx.new_session alone, so bars replayed
  as warm-up after a restart can't reset it twice.
- ctx.local_time is exchange-local time; bar.ts is UTC.
- A refused order doesn't count as the day's trade: "traded" is set once ctx.position
  shows a fill.
"""

from datetime import time

NAME = "Opening range, one trade a day"
SYMBOL = "MES"          # Micro E-mini S&P 500 futures, tick 0.25
TIMEFRAME = "1m"

RANGE_START = time(8, 30)
RANGE_END = time(8, 45)     # opening range: the first 15 minutes of regular hours
LAST_ENTRY = time(14, 0)
STOP_TICKS = 24             # 6 points on MES
TARGET_TICKS = 48           # 12 points on MES
ENTRY_TAG = "or-entry"


def on_bar(bar, ctx):
    now = ctx.local_time
    today = now.date().isoformat()
    s = ctx.state

    # A new trading day: start fresh. Comparing the stored date is safe on any bar.
    if s.get("day") != today:
        s.clear()
        s["day"] = today

    # Build the opening range from bars that close inside it.
    if RANGE_START < now.time() <= RANGE_END and ctx.session == "rth":
        s["range_high"] = max(s.get("range_high", bar.high), bar.high)
        s["range_low"] = min(s.get("range_low", bar.low), bar.low)
        return None

    if ctx.position != 0:
        s["traded"] = True          # the entry filled: no more entries today
        if not ctx.can("broker_brackets"):
            return own_exit(bar, ctx)
        return None

    if s.get("traded") or "range_high" not in s or now.time() >= LAST_ENTRY or ctx.session != "rth":
        return None
    if any(w.tag == ENTRY_TAG for w in ctx.working):
        return None

    if bar.close > s["range_high"]:
        side, why = "BUY", f"Close {bar.close} broke above today's opening range high {s['range_high']}."
    elif bar.close < s["range_low"]:
        side, why = "SELL", f"Close {bar.close} broke below today's opening range low {s['range_low']}."
    else:
        return None

    if ctx.can("broker_brackets"):
        return Order(side, 1, stop_loss_ticks=STOP_TICKS, take_profit_ticks=TARGET_TICKS, tag=ENTRY_TAG,
                     reason=why + " One trade a day; stop and target held at the broker.")
    return Order(side, 1, tag=ENTRY_TAG, reason=why + " One trade a day; the strategy manages its own stop.")


def own_exit(bar, ctx):
    tick = 0.25
    direction = 1 if ctx.position > 0 else -1
    stop = ctx.avg_price - direction * STOP_TICKS * tick
    target = ctx.avg_price + direction * TARGET_TICKS * tick
    if (direction > 0 and bar.close <= stop) or (direction < 0 and bar.close >= stop):
        return Flatten(reason=f"Own stop: close {bar.close} reached the stop {stop}.")
    if (direction > 0 and bar.close >= target) or (direction < 0 and bar.close <= target):
        return Flatten(reason=f"Own target: close {bar.close} reached the target {target}.")
    return None


# Where this loses money: on days when price breaks out of the opening range and then
# reverses back through it, the one trade of the day is stopped out, and there is no
# second chance. Very narrow opening ranges make false breakouts more likely.
