"""Breakout with broker brackets where the account supports them (Moonlight contract v0.2).

Buys when a closed bar breaks above the highest high of the previous 20 bars, during
regular trading hours. Where the account holds brackets at the broker, the stop and
target go with the order. Where it doesn't, the strategy keeps its own stop and target
in ctx.state and closes the position itself.

Contract points used:
- ctx.can("broker_brackets") is asked at runtime, not declared, so this one file runs on
  accounts with and without broker brackets.
- Brackets rest at the broker and survive a disconnect, so they are preferred.
- stop_loss_ticks and take_profit_ticks are whole TICKS (MNQ: 4 ticks per point).
- The 20-bar window is a bounded deque at module level: it resets on restart, and the
  warm-up bars Moonlight delivers on startup refill it. The stop and target of an open
  position must survive a restart, so they go in ctx.state.
- ctx.position is this slot only; the strategy never assumes it is the only one running.
"""

from collections import deque

NAME = "20-bar breakout, brackets or own stop"
SYMBOL = "MNQ"
TIMEFRAME = "1m"

TICK = 0.25
LOOKBACK = 20
STOP_TICKS = 60         # 15 points
TARGET_TICKS = 120      # 30 points

highs = deque(maxlen=LOOKBACK)   # price history only; warm-up bars rebuild it


def on_bar(bar, ctx):
    action = decide(bar, ctx)
    highs.append(bar.high)
    return action


def decide(bar, ctx):
    if ctx.position != 0:
        if ctx.can("broker_brackets"):
            return None
        return own_exit(bar, ctx)

    ctx.state.pop("own_stop", None)
    ctx.state.pop("own_target", None)

    if ctx.session != "rth" or len(highs) < LOOKBACK or ctx.working:
        return None
    if bar.close <= max(highs):
        return None

    reason = f"Close {bar.close} broke above the {LOOKBACK}-bar high {max(highs)}."
    if ctx.can("broker_brackets"):
        return Order("BUY", 1, stop_loss_ticks=STOP_TICKS, take_profit_ticks=TARGET_TICKS, tag="breakout",
                     reason=reason + " Stop and target held at the broker.")
    # No broker brackets: remember where the stop and target are, relative to this close.
    ctx.state["own_stop"] = bar.close - STOP_TICKS * TICK
    ctx.state["own_target"] = bar.close + TARGET_TICKS * TICK
    return Order("BUY", 1, tag="breakout", reason=reason + " Stop and target managed by the strategy.")


def own_exit(bar, ctx):
    stop = ctx.state.get("own_stop", ctx.avg_price - STOP_TICKS * TICK)
    target = ctx.state.get("own_target", ctx.avg_price + TARGET_TICKS * TICK)
    if bar.low <= stop:
        return Flatten(reason=f"Own stop: the bar traded down to {bar.low}, at or below the stop {stop}.")
    if bar.high >= target:
        return Flatten(reason=f"Own target: the bar traded up to {bar.high}, at or above the target {target}.")
    return None


# Where this loses money: in choppy, range-bound sessions most breakouts fail and come
# back, so the stop is hit often. Without broker brackets the strategy looks at each closed
# bar's low and high, so a stop touched inside the bar is seen, but not until the bar
# closes, and the exit is a market order, so gaps and fast moves can fill well past it.
