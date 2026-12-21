# The Moonlight strategy contract, v0.2 (plain form)

This page is for an AI writing a strategy file for Moonlight, and for the trader reading
along. It restates the Moonlight strategy contract v0.2. The canonical prompt
([`src/moonlight_strategies/prompt_contract_v0.2.txt`](../src/moonlight_strategies/prompt_contract_v0.2.txt))
says the same thing in the words a trader pastes into their AI.

## The split

**Your strategy is a single Python file. It decides WHAT and WHEN. Moonlight decides HOW
MUCH and WHETHER.**

Moonlight is built to emit prompts and accept files. It never writes or edits strategy
logic. The trading idea comes from the trader and their AI.

## The file

Declared at the top, as plain text:

```python
NAME = "..."        # short name, shown in the app
SYMBOL = "MNQ"      # the one instrument this strategy trades
TIMEFRAME = "1m"    # the bar size it expects
```

- Required: `def on_bar(bar, ctx)`.
- Optional: `def on_start(ctx)`, `def on_stop(ctx)`.
- SYMBOL and TIMEFRAME are declared by the strategy because choosing an instrument and a
  bar size is a market opinion, so Moonlight must not make it.
- One symbol per strategy. One slot, one strategy, one account.

## What `on_bar` may return

`None`, one action, or a **list** of actions (scaling in or out needs several):

```python
Order(side, qty, type="market"|"limit"|"stop", price=None,
      stop_loss_ticks=None, take_profit_ticks=None, tag="", reason="")
Flatten(reason="")      # close the position, whatever size it currently is
Cancel(tag)             # pull a working order
```

- `side` is `"BUY"` or `"SELL"`.
- `qty` is a **request**: a whole positive number of contracts. Moonlight may reduce it
  or refuse the order.
- `type` is `"market"`, `"limit"` or `"stop"`. Limit and stop orders need `price`.
- **Stops and targets are in TICKS, not points.** `stop_loss_ticks=80` on MNQ is 20
  points. The parameter names carry the unit so there is nothing to misread. A value in
  points puts the stop in the wrong place (on MNQ, four times too close).
- Brackets (`stop_loss_ticks`, `take_profit_ticks`) are placed **at the broker** and
  survive a disconnect.
- `tag` is the strategy's own label for an order. Cancelling is by tag, so a strategy
  never tracks broker order IDs.
- **Every order needs a plain-language `reason`.** It appears in the trader's log; it is
  how the trader knows why the strategy traded.

`Order`, `Flatten` and `Cancel` are provided by Moonlight: the file uses them without an
import.

## What Moonlight provides on every call

`bar`: `symbol`, `ts` (UTC), `open`, `high`, `low`, `close`, `volume`. Closed bars only,
in order, never repeated, never partial.

`ctx`:

| Field | Meaning |
|---|---|
| `ctx.position` | signed contracts, **this slot only**, negative for short |
| `ctx.avg_price` | average price of the open position; needed by any exit logic |
| `ctx.balance` | the balance the firm or broker reports |
| `ctx.symbol` | the instrument |
| `ctx.working` | orders resting at the broker, each with `.tag .side .qty .type .price` |
| `ctx.state` | a dict that **survives restarts**: JSON-serializable, 64 KB max |
| `ctx.session` | `"rth"`, `"overnight"` or `"closed"` |
| `ctx.new_session` | true on the first bar of a session |
| `ctx.local_time` | exchange-local time |
| `ctx.flat_by` | when the prop firm or broker requires this account flat, or `None` |
| `ctx.can("broker_brackets")` | whether this account can hold brackets at the broker |
| `ctx.log("...")` | write a line to the trader's log |

**`ctx.state` fixes the quiet failure.** Module-level variables die on restart. Warm-up
bars rebuild a moving average, but not "I already took my one trade today" or "I'm in the
second leg of a scale-in". Anything that must outlive a restart goes in `ctx.state`.

**Session context informs the strategy; Moonlight remains authoritative.**

**Capabilities are asked at runtime, not declared.** That lets one file run on accounts
with and without broker brackets:

```python
if ctx.can("broker_brackets"):
    return Order("BUY", 1, stop_loss_ticks=80, reason="...")
return Order("BUY", 1, reason="...")   # manage the stop in-strategy
```

## What Moonlight guarantees

- `on_bar` is called once per closed bar, never concurrently with itself.
- Warm-up bars are delivered on startup, so a 21-bar average is ready immediately rather
  than 21 bars later.
- Moonlight runs a strategy on warm-up bars, but none of the orders it returns on warm-up
  bars are sent. The same goes for `Flatten` and `Cancel`: nothing returned on a warm-up bar
  reaches the broker. Only actions returned on live bars are sent.
- The file is never modified and never leaves the trader's computer.
- If an order is refused, the journal names the rule and the reason.

## What the file must NOT do

- Import anything outside the Python standard library, `numpy` and `pandas`. Nothing else
  is bundled and nothing is installed at runtime.
- Read or write files, or make network calls.
- Name an account, a broker, a prop firm or a venue.
- Place an order itself or talk to a broker.
- Assume its requested size is honoured, or that an order filled (check `ctx.position`
  on the next bar).
- Assume it is the only strategy running.
- Implement daily loss limits, drawdown rules or position caps. Moonlight enforces the
  prop firm's or broker's limits and the trader's own risk settings, and may reduce or
  refuse orders.

## One copy per slot

- A strategy runs in a slot. `ctx.position` is that slot's position only.
- A strategy applied to another slot is a **copy**: a separate file, labelled as a copy,
  expected to need per-slot changes (symbol, timeframe, account rules), and checked again
  for that slot. Copies share no code and no state.
- When the trader applies a strategy to a slot, Moonlight is built to write a prompt
  describing that slot; the trader gives it to their AI; the adapted copy comes back and is
  checked for that slot. Moonlight never touches the logic.

## How a file is checked

Moonlight is built to check the file format (the same checks as this kit's
`moonlight-strategies check`) and then, when the file is applied to a slot, what can't
adapt: is SYMBOL tradeable on that account, is TIMEFRAME available, does the firm permit
automation on that account type, and do the firm's standing rules conflict with what the
strategy does. The per-slot part is not in this kit.

A file written to an older Moonlight format (for example a `Strategy` class, `on_bar_close`,
`MarketOrder`, or `stop_loss=` without `_ticks`) gets: "This strategy was written for an
older Moonlight format. Copy this prompt to your AI to update it." The contract has no
version label inside the strategy file; a file is judged by what it uses.

## Confirmed by Moonlight

- Warm-up bars: Moonlight runs a strategy on warm-up bars, but none of the orders (or other
  actions) it returns on warm-up bars are sent. The replay does the same: it checks actions
  returned on warm-up bars and does not send them.

## Where this kit had to choose (not stated by the contract)

These are assumptions of this kit's checker and replay, flagged so they can be confirmed
against Moonlight's runtime:

- `bar.ts` is the bar's start time (the contract says UTC, not start or end).
- `ctx.local_time` is a timezone-aware exchange-local datetime: the bar's close time.
- `ctx.flat_by` is a timezone-aware exchange-local datetime for the current trading day
  (so `ctx.local_time >= ctx.flat_by` and `ctx.flat_by - ctx.local_time` both work).
- Order: `on_start(ctx)`, then warm-up bars through `on_bar`, then live bars. The contract
  gives a strategy no way to tell a warm-up bar from a live one.
- Bracket legs appear in `ctx.working` with the parent order's tag.
- `ctx.new_session` is true on the first bar of each session in the sample, and is not
  set again by a restart.
