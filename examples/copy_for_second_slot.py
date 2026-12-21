"""COPY for a second slot: the 20-bar breakout, adapted for MES on 5-minute bars.

This file is a copy of brackets_or_own_stop.py, labelled as a copy. Moonlight applies
one copy of a strategy per slot: the copy is a separate file, checked again for the slot
it is applied to, and it shares no code and no state with the original. Change it
freely for this slot; the original is untouched.

What changed for this slot (and nothing else):
- SYMBOL "MNQ" -> "MES" (tick 0.25 points, like MNQ).
- TIMEFRAME "1m" -> "5m", so the lookback covers 20 five-minute bars.
- Stop and target widened in ticks for the bigger bars.
- NAME says it is a copy, so the two slots are easy to tell apart in the app.

Contract points used: the same as the original. ctx.can("broker_brackets") decides between
broker brackets and an own stop; stops and targets are whole ticks; the stop and target of
an open position are kept in ctx.state so they survive a restart.
"""

from collections import deque

NAME = "20-bar breakout (copy for MES 5m slot)"
SYMBOL = "MES"
TIMEFRAME = "5m"

TICK = 0.25
LOOKBACK = 20
STOP_TICKS = 32         # 8 points on MES
TARGET_TICKS = 64       # 16 points on MES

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

    reason = f"Close {bar.close} broke above the {LOOKBACK}-bar high {max(highs)} on 5-minute bars."
    if ctx.can("broker_brackets"):
        return Order("BUY", 1, stop_loss_ticks=STOP_TICKS, take_profit_ticks=TARGET_TICKS, tag="breakout",
                     reason=reason + " Stop and target held at the broker.")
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


# Where this loses money: the same as the original. Failed breakouts in range-bound
# sessions hit the stop, and with 5-minute bars an own stop is checked only every five
# minutes, so it can fill far past its level.
