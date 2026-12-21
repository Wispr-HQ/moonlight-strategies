"""First demo trade starter (Moonlight contract v0.2).

Buys one contract on the first closed bar after the slot is armed, protected by a stop
and a target. Use it on a demo account to see an order go through end to end. It is not
a trading idea.

Contract points used:
- NAME, SYMBOL and TIMEFRAME are declared at the top, as plain text.
- on_bar(bar, ctx) is called once per closed bar and returns None, one action, or a list.
- Order, Flatten and Cancel need no import: Moonlight provides them.
- Stops and targets are in TICKS, not points. On MNQ one tick is 0.25 points, so
  40 ticks is 10 points.
- ctx.can("broker_brackets") asks whether this account can hold a bracket at the
  broker. If it can't, the strategy watches its own stop and target on each closed bar.
- "Already took the demo trade" lives in ctx.state, so a restart doesn't trade again.
- qty is a request: Moonlight may reduce or refuse the order. The strategy never
  assumes a fill; it checks ctx.position on the next bar.
"""

NAME = "First demo trade"
SYMBOL = "MNQ"          # Micro E-mini Nasdaq-100 futures
TIMEFRAME = "1m"

TICK = 0.25             # MNQ tick size, in points
STOP_TICKS = 40         # 10 points
TARGET_TICKS = 40       # 10 points
ENTRY_TAG = "demo-entry"


def on_start(ctx):
    ctx.log("First demo trade starter is running.")


def on_bar(bar, ctx):
    # 1. In a position: the demo trade filled. Remember that across restarts.
    if ctx.position != 0:
        if not ctx.state.get("demo_trade_filled"):
            ctx.state["demo_trade_filled"] = True
            ctx.log(f"Demo trade filled at {ctx.avg_price}.")
        if ctx.can("broker_brackets"):
            return None  # the broker holds the stop and target
        return manage_own_exit(bar, ctx)

    # 2. Flat after the demo trade: done for good (ctx.state survives restarts).
    if ctx.state.get("demo_trade_filled"):
        return None

    # 3. Flat, no trade yet. Don't send a second entry while one is still working.
    if any(w.tag == ENTRY_TAG for w in ctx.working):
        return None

    # If Moonlight refused or reduced to zero an earlier request, we simply ask again on
    # the next bar; Moonlight's log names the rule that refused it.
    if ctx.can("broker_brackets"):
        return Order("BUY", 1, stop_loss_ticks=STOP_TICKS, take_profit_ticks=TARGET_TICKS, tag=ENTRY_TAG,
                     reason="First demo trade: buy 1 contract on the first closed bar, with a 40-tick stop "
                            "and a 40-tick target held at the broker.")
    return Order("BUY", 1, tag=ENTRY_TAG,
                 reason="First demo trade: buy 1 contract on the first closed bar. This account has no broker "
                        "brackets, so the strategy watches a 40-tick stop and target itself.")


def manage_own_exit(bar, ctx):
    """Stop and target checked on each closed bar, for accounts without broker brackets."""
    stop = ctx.avg_price - STOP_TICKS * TICK
    target = ctx.avg_price + TARGET_TICKS * TICK
    if bar.close <= stop:
        return Flatten(reason=f"Demo trade: price closed at or below the 40-tick stop ({stop}).")
    if bar.close >= target:
        return Flatten(reason=f"Demo trade: price closed at or above the 40-tick target ({target}).")
    return None


# Where this loses money: it buys without any market view, so any fall of 40 ticks
# before a rise of 40 ticks hits the stop. Without broker brackets the stop is only
# checked at each bar close, so a fast move can go well past it, and nothing protects
# the position while the computer or Moonlight is down.
