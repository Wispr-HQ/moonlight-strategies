"""Pullback limit entries that respect the session and the flat-by time (Moonlight contract v0.2).

During regular trading hours, rests a buy limit order a few ticks under the 20-bar average
when price is above it. Stops opening trades 15 minutes before ctx.flat_by, pulls its
working order, and closes its position 5 minutes before ctx.flat_by.

Contract points used:
- ctx.flat_by is when the prop firm or broker requires this account flat, or None when
  there is no such time. Moonlight stays authoritative and enforces it anyway; the
  strategy is informed so it can stop opening trades in time.
- ctx.session is "rth", "overnight" or "closed"; ctx.local_time is exchange-local.
- A limit order needs a price, rounded to the tick. Cancel(tag) pulls it by its tag,
  so the strategy never tracks broker order IDs.
- ctx.working lists orders resting at the broker, each with .tag .side .qty .type .price.
- The 20-bar window is price history: warm-up bars rebuild it after a restart.
"""

from collections import deque
from datetime import timedelta

NAME = "Pullback limit, flat before the flat-by time"
SYMBOL = "MNQ"
TIMEFRAME = "1m"

TICK = 0.25
LOOKBACK = 20
PULLBACK_TICKS = 8          # rest the limit 8 ticks (2 points) under the average
REPRICE_TICKS = 8           # move the resting order only when the target price moved 8 ticks
STOP_TICKS = 40
TARGET_TICKS = 40
NO_NEW_TRADES_BEFORE_FLAT = timedelta(minutes=15)
CLOSE_BEFORE_FLAT = timedelta(minutes=5)
TAG = "pullback"

closes = deque(maxlen=LOOKBACK)


def on_bar(bar, ctx):
    closes.append(bar.close)
    resting = [w for w in ctx.working if w.tag == TAG and w.type == "limit"]

    # Near the flat-by time: pull the resting entry, then close the position.
    if ctx.flat_by is not None:
        left = ctx.flat_by - ctx.local_time
        if left <= CLOSE_BEFORE_FLAT and ctx.position != 0:
            return Flatten(reason=f"Closing {CLOSE_BEFORE_FLAT.seconds // 60} minutes before the flat-by time "
                                  f"{ctx.flat_by:%H:%M}.")
        if left <= NO_NEW_TRADES_BEFORE_FLAT:
            if resting:
                return Cancel(TAG)
            return None

    # Only open trades during regular hours. Pull a resting entry when the session ends.
    if ctx.session != "rth":
        return Cancel(TAG) if resting else None

    if ctx.position != 0:
        if ctx.can("broker_brackets"):
            return None             # the broker holds the stop and target
        return own_exit(bar, ctx)

    if len(closes) < LOOKBACK:
        return None

    average = sum(closes) / len(closes)
    if bar.close <= average:
        return Cancel(TAG) if resting else None     # trend gone: don't leave the order behind

    price = round((average - PULLBACK_TICKS * TICK) / TICK) * TICK
    if resting:
        if abs(resting[0].price - price) < REPRICE_TICKS * TICK:
            return None             # close enough: leave the order where it is
        # Move the order: pull the old one, send the new one, in the same list.
        actions = [Cancel(TAG)]
    else:
        actions = []

    if ctx.can("broker_brackets"):
        order = Order("BUY", 1, type="limit", price=price, stop_loss_ticks=STOP_TICKS,
                      take_profit_ticks=TARGET_TICKS, tag=TAG,
                      reason=f"Price is above the {LOOKBACK}-bar average {average:.2f}; buy a pullback at {price}.")
    else:
        order = Order("BUY", 1, type="limit", price=price, tag=TAG,
                      reason=f"Price is above the {LOOKBACK}-bar average {average:.2f}; buy a pullback at {price}. "
                             "No broker brackets on this account, so the strategy watches its own stop and target.")
    return actions + [order]


def own_exit(bar, ctx):
    """Stop and target checked on each closed bar, for accounts without broker brackets."""
    stop = ctx.avg_price - STOP_TICKS * TICK
    target = ctx.avg_price + TARGET_TICKS * TICK
    if bar.close <= stop:
        return Flatten(reason=f"Own stop: close {bar.close} is at or below the stop {stop}.")
    if bar.close >= target:
        return Flatten(reason=f"Own target: close {bar.close} is at or above the target {target}.")
    return None


# Where this loses money: when the trend turns, the pullback limit fills just as price
# keeps falling, and the stop is hit. In strong trends price may never pull back, so the
# order sits unfilled while the move happens. Without broker brackets the stop is only
# checked at each bar close, so a fast move can fill well past it.
