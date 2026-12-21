"""The replay: run a strategy over synthetic sample bars with simple simulated fills.

Simulated fills, for checking the file only. Not a market result.

The replay exists to find files that crash or return things Moonlight can't use. It
computes no profit or loss, no balance changes and no equity curve, on purpose.

What it simulates (assumptions of this checker, not promises about Moonlight's engine,
except where marked confirmed):

- on_start(ctx), then warm-up bars, then live bars. Actions returned on warm-up bars are
  checked but not sent (confirmed by Moonlight: it runs a strategy on warm-up bars, but
  none of the orders or other actions it returns on warm-up bars are sent).
- Market orders fill at the next bar's open. Limit and stop orders fill when a later bar
  trades through their price. Orders rest at the broker across a restart.
- Broker brackets: when an order with stop_loss_ticks / take_profit_ticks fills, a stop
  leg and a target leg appear in ctx.working with the order's tag. When one leg fills the
  other is pulled; both are pulled when the position goes flat.
- One refused order: the first order sent on a live bar is refused, to check the file
  copes. Orders with brackets are refused when the run has no broker brackets.
- Flat-by (run 1 only): new orders that would open or add to a position are refused
  from the flat-by time until the trading day ends, and any open position is closed at
  the first bar at or after the flat-by time.
- A restart halfway: on_stop(ctx), then the module is loaded again from scratch (module
  variables reset), ctx.state is restored through JSON, on_start(ctx) runs, warm-up bars
  are delivered again, and the replay continues.
"""

from __future__ import annotations

import json
import math
import traceback
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Callable

from .interface import (
    CTX_FIELDS, ORDER_TYPES, SIDES, STATE_LIMIT_BYTES, Bar, Cancel, Flatten, Order, Working,
)
from .messages import Problem
from .sample_bars import EXCHANGE_TZ, SampleBar, tick_size

MAX_EVENTS = 400
MAX_LOG_EVENTS = 50
WARMUP_BARS = 60


@dataclass
class RunConfig:
    label: str
    broker_brackets: bool
    flat_by: str | None  # "HH:MM" exchange-local, or None
    restart: bool = True
    refuse_first: bool = True
    warmup: int = WARMUP_BARS
    balance: float = 50000.0  # a fixed sample number; the replay never changes it

    def flat_by_time(self) -> time | None:
        if not self.flat_by:
            return None
        h, m = self.flat_by.split(":")
        return time(int(h), int(m))


DEFAULT_RUNS = [
    RunConfig("Run 1: broker brackets available, flat-by 15:10 exchange time", True, "15:10"),
    RunConfig("Run 2: no broker brackets, no flat-by time", False, None),
]


class ReplayContext:
    """The replay's ctx. Read-only apart from the contents of ctx.state."""

    __slots__ = ("_sim", "_state", "_bar")

    def __init__(self, sim: "Simulator", state: dict) -> None:
        object.__setattr__(self, "_sim", sim)
        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "_bar", None)

    # account and position, this slot only
    @property
    def position(self) -> int:
        return self._sim.position

    @property
    def avg_price(self) -> float | None:
        return self._sim.avg_price

    @property
    def balance(self) -> float:
        return self._sim.cfg.balance

    @property
    def symbol(self) -> str:
        return self._sim.symbol

    @property
    def working(self) -> list[Working]:
        return [Working(o.tag, o.side, o.qty, o.type, o.price) for o in self._sim.orders if o.kind != "flatten"]

    @property
    def state(self) -> dict:
        return self._state

    @state.setter
    def state(self, value: dict) -> None:
        object.__setattr__(self, "_state", value)

    # session
    @property
    def session(self) -> str:
        return self._bar.session if self._bar else "closed"

    @property
    def new_session(self) -> bool:
        return self._sim.new_session

    @property
    def local_time(self) -> datetime | None:
        return self._bar.close_local if self._bar else None

    @property
    def flat_by(self) -> datetime | None:
        return self._sim.flat_by_for(self._bar) if self._bar else None

    def can(self, capability: str) -> bool:
        return capability == "broker_brackets" and self._sim.cfg.broker_brackets

    def log(self, message: Any = "") -> None:
        self._sim.event("log", f"ctx.log: {str(message)[:200]}")
        self._sim.counts["logs"] += 1

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "state":
            object.__setattr__(self, "_state", value)
            return
        raise AttributeError(f"ctx.{name} is set by Moonlight and can't be assigned; keep your own values in ctx.state")

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(f"Moonlight's ctx has no '{name}'. ctx provides: {', '.join(CTX_FIELDS)}")


@dataclass
class SimOrder:
    id: int
    kind: str  # "order", "stop_leg", "target_leg", "flatten"
    side: str
    qty: int
    type: str
    price: float | None
    tag: str
    sl_ticks: int | None = None
    tp_ticks: int | None = None
    group: int | None = None


@dataclass
class StrategyCrash(Exception):
    problem: Problem


class Simulator:
    """One replay run over the sample bars."""

    def __init__(self, cfg: RunConfig, bars: list[SampleBar], load_module: Callable[[], Any],
                 strategy_path: str, src_lines: list[str], call_guard: Callable[[Callable[[], Any]], Any]) -> None:
        self.cfg, self.bars, self.load_module = cfg, bars, load_module
        self.path, self.src_lines, self.call_guard = strategy_path, src_lines, call_guard
        self.symbol = bars[0].bar.symbol if bars else "MNQ"
        self.tick = tick_size(self.symbol)
        self.position, self.avg_price = 0, None
        self.orders: list[SimOrder] = []
        self.next_id = 1
        self.events: list[dict] = []
        self._log_events = 0
        self.counts = {"bars": 0, "warmup_bars": 0, "orders_sent": 0, "fills": 0, "refusals": 0, "cancels": 0,
                       "flattens": 0, "logs": 0, "returned_in_warmup": 0}
        self.problems: list[Problem] = []
        self.sent_signatures: list[tuple[int, tuple]] = []
        self.refused_once = False
        self.new_session = False
        # True on the first bar of each session in the sample. Fixed per bar, so warm-up bars
        # delivered again after a restart report the same value they did the first time.
        self._new_session_at = [i == 0 or (b.session, b.trading_day) != (bars[i - 1].session, bars[i - 1].trading_day)
                                for i, b in enumerate(bars)]
        self._bar_index = -1
        self._phase = "loading the file"
        self.restart_index: int | None = None
        self.crashed = False
        self.module = None
        self.ctx: ReplayContext | None = None

    # -- helpers ----------------------------------------------------------------------
    def fmt(self, price: float | None) -> str:
        if price is None:
            return "-"
        digits = max(0, len(f"{self.tick:.10f}".rstrip("0").split(".")[1]))
        return f"{price:.{digits}f}"

    def event(self, kind: str, text: str) -> None:
        # Log lines have their own small allowance so they can't crowd out orders and fills.
        if kind == "log":
            if self._log_events >= MAX_LOG_EVENTS:
                return
            self._log_events += 1
        elif len(self.events) - self._log_events >= MAX_EVENTS:
            return
        sb = self.bars[self._bar_index] if 0 <= self._bar_index < len(self.bars) else None
        self.events.append({
            "kind": kind, "text": text,
            "ts": sb.bar.ts.strftime("%Y-%m-%d %H:%M UTC") if sb else "",
            "local": sb.close_local.strftime("%a %H:%M") if sb else "",
        })

    def flat_by_for(self, sb: SampleBar) -> datetime | None:
        t = self.cfg.flat_by_time()
        if t is None:
            return None
        return datetime.combine(sb.trading_day, t, EXCHANGE_TZ)

    def problem(self, check: str, message: str, paste: str, line: int | None = None, warning: bool = False) -> None:
        for p in self.problems:
            if p.check == check and p.message == message:
                return
        self.problems.append(Problem(check=check, message=message, paste=paste, line=line, warning=warning))

    def origin_line(self, obj: Any) -> int | None:
        o = getattr(obj, "_origin", None)
        return o[1] if o and o[0] == self.path else None

    # -- running the strategy ------------------------------------------------------------
    def call(self, what: str, fn: Callable[[], Any]) -> Any:
        try:
            result = self.call_guard(fn)
        except StrategyCrash:
            raise
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - a strategy may raise anything
            raise StrategyCrash(self.crash_problem(exc, what)) from None
        self.check_state(what)
        return result

    def crash_problem(self, exc: BaseException, what: str) -> Problem:
        # lookup_lines=False: don't read the strategy file again, we have its lines already.
        frames = traceback.StackSummary.extract(traceback.walk_tb(exc.__traceback__), lookup_lines=False) \
            if exc.__traceback__ else []
        line = None
        for fr in frames:
            if fr.filename == self.path:
                line = fr.lineno
        code = self.src_lines[line - 1].strip() if line and line <= len(self.src_lines) else ""
        sb = self.bars[self._bar_index] if 0 <= self._bar_index < len(self.bars) else None
        when = f" on the bar at {sb.bar.ts.strftime('%Y-%m-%d %H:%M UTC')}" if sb and what.startswith("on_bar") else ""
        kind = type(exc).__name__
        msg = str(exc) or "(no message)"
        where = f"Line {line}" if line else "The file"
        hint = ""
        if isinstance(exc, KeyError) and (("state" in code) or (exc.args and not isinstance(exc.args[0], str))):
            hint = (" After a restart ctx.state comes back through JSON: keys are text and tuples become lists. "
                    "Use ctx.state.get(...) with a default.")
        elif isinstance(exc, KeyError) or "NoneType" in msg:
            hint = " Check for missing values before using them."
        if isinstance(exc, PermissionError) and str(exc).startswith("Moonlight strategies"):
            hint = " A strategy may not read or write files, use the network or start programs."
        text = f"{where} raised {kind}: {msg}{when}, {what}.{hint}"
        paste = (f"My Moonlight strategy crashed in the checker's replay: {where.lower()} raised {kind}: {msg}{when}, "
                 f"{what}." + (f" The line is: {code}" if code else "") +
                 " Fix it so the strategy doesn't crash in that case. Remember that Moonlight delivers warm-up bars "
                 "on startup, may refuse or reduce any order, and restarts the strategy with ctx.state restored "
                 "but module variables reset.")
        return Problem(check="replay", message=text, paste=paste, line=line)

    def check_state(self, what: str) -> None:
        state = self.ctx.state if self.ctx else {}
        if not isinstance(state, dict):
            raise StrategyCrash(Problem(
                check="state", message=f"ctx.state was replaced by a {type(state).__name__} {what}. ctx.state must "
                "stay a dict.", paste="In my Moonlight strategy, keep ctx.state a dict: set keys on it "
                "(ctx.state[\"key\"] = value) and never assign something else to ctx.state."))
        try:
            text = json.dumps(state)
        except (TypeError, ValueError) as exc:
            bad = next((k for k, v in state.items() if not _json_ok(k, v)), None)
            where = f" (key {bad!r})" if bad is not None else ""
            raise StrategyCrash(Problem(
                check="state", message=f"ctx.state holds something that isn't JSON-serializable{where} {what}: "
                f"{exc}. ctx.state must survive a restart as JSON.",
                paste="In my Moonlight strategy, store only JSON-friendly values in ctx.state: text, numbers, "
                "True/False, None, lists and dicts with text keys. Store dates and times as text, for example "
                "bar.ts.isoformat() or ctx.local_time.date().isoformat().")) from None
        if len(text.encode("utf-8")) > STATE_LIMIT_BYTES:
            raise StrategyCrash(Problem(
                check="state", message=f"ctx.state grew past 64 KB ({len(text.encode('utf-8')) // 1024} KB) "
                f"{what}. ctx.state is capped at 64 KB.",
                paste="In my Moonlight strategy, keep ctx.state small (under 64 KB): store only facts that must "
                "survive a restart, not price history; warm-up bars rebuild indicators."))

    def start(self, state: dict) -> None:
        self.module = self.call("while loading the file", self.load_module)
        self.ctx = ReplayContext(self, state)
        fn = getattr(self.module, "on_start", None)
        if callable(fn):
            self.call("in on_start", lambda: fn(self.ctx))

    def stop(self) -> None:
        fn = getattr(self.module, "on_stop", None)
        if callable(fn):
            self.call("in on_stop", lambda: fn(self.ctx))

    def deliver(self, index: int, warmup: bool, phase: str) -> None:
        self._bar_index = index
        sb = self.bars[index]
        self.new_session = self._new_session_at[index]
        object.__setattr__(self.ctx, "_bar", sb)
        self.counts["bars"] += 1
        if warmup:
            self.counts["warmup_bars"] += 1
        on_bar = self.module.on_bar
        result = self.call(phase, lambda: on_bar(sb.bar, self.ctx))
        actions = self.normalize(result)
        for a in actions:
            self.validate(a)
        if warmup:
            if actions:
                self.counts["returned_in_warmup"] += len(actions)
            return
        for a in actions:
            self.apply(a, index, sb)

    def run(self) -> None:
        n = len(self.bars)
        warm = min(self.cfg.warmup, max(0, n // 4))
        self.restart_index = (warm + n) // 2 if self.cfg.restart else None
        state: dict = {}
        try:
            self.start(state)
            for i in range(warm):
                self.deliver(i, True, "on a warm-up bar")
            for i in range(warm, n):
                if self.restart_index is not None and i == self.restart_index:
                    self._bar_index = i - 1
                    self.stop()
                    restored = json.loads(json.dumps(self.ctx.state))
                    self._bar_index = i
                    self.event("restart", f"Simulated restart: on_stop ran, the file was loaded again (module "
                               f"variables reset), ctx.state was restored from JSON, on_start ran and "
                               f"{min(warm, i)} warm-up bars were delivered again.")
                    self.start(restored)
                    for j in range(max(0, i - warm), i):
                        self.deliver(j, True, "on a warm-up bar after the simulated restart")
                self._bar_index = i
                self.process_fills(self.bars[i])
                phase = "on a live bar"
                if self.restart_index is not None and i >= self.restart_index:
                    phase = "on a live bar after the simulated restart"
                self.deliver(i, False, phase)
            self.stop()
        except StrategyCrash as crash:
            self.crashed = True
            self.problems.append(crash.problem)

    # -- actions ------------------------------------------------------------------------
    def normalize(self, result: Any) -> list:
        if result is None:
            return []
        if isinstance(result, (Order, Flatten, Cancel)):
            return [result]
        if isinstance(result, list):
            good = []
            for item in result:
                if item is None:
                    continue
                if isinstance(item, (Order, Flatten, Cancel)):
                    good.append(item)
                else:
                    self.bad_return(item, inside_list=True)
            return good
        self.bad_return(result)
        return []

    def bad_return(self, value: Any, inside_list: bool = False) -> None:
        kind = type(value).__name__
        where = "a list containing " if inside_list else ""
        if kind in ("Order", "Flatten", "Cancel"):
            msg = (f"on_bar returned {where}an {kind} that isn't Moonlight's {kind} (the file defines or imports "
                   "its own). Moonlight only understands its own Order, Flatten and Cancel.")
        elif kind == "tuple":
            msg = f"on_bar returned {where}a tuple. To send several actions, return a list: [Order(...), Order(...)]."
        else:
            msg = (f"on_bar returned {where}a {kind}. on_bar returns None, one Order, Flatten or Cancel, or a list "
                   "of them.")
        self.problem("actions", msg, "In my Moonlight strategy, make on_bar return None, Order(...), Flatten(...), "
                     "Cancel(tag), or a list of these, using the Order, Flatten and Cancel Moonlight provides.")

    def validate(self, a: Any) -> None:
        line = self.origin_line(a)
        at = f"Line {line}" if line else "on_bar"
        if isinstance(a, Order):
            if a.side not in SIDES:
                self.problem("actions", f"{at} sent an order with side {a.side!r}. Side is \"BUY\" or \"SELL\".",
                             "In my Moonlight strategy, write every order side as \"BUY\" or \"SELL\".", line)
            if isinstance(a.qty, bool) or not isinstance(a.qty, int) or a.qty <= 0:
                self.problem("actions", f"{at} sent an order with qty {a.qty!r}. qty is a whole positive number of "
                             "contracts, like 1.", "In my Moonlight strategy, make every order's qty a whole positive "
                             "number of contracts (an int like 1, not 1.5, 0 or True).", line)
            if a.type not in ORDER_TYPES:
                self.problem("actions", f"{at} sent an order of type {a.type!r}. Contract v0.2 has \"market\", "
                             "\"limit\" and \"stop\".", "In my Moonlight strategy, use only type=\"market\", "
                             "\"limit\" or \"stop\" (lower case).", line)
            elif a.type in ("limit", "stop"):
                if not _is_number(a.price) or a.price <= 0:
                    self.problem("actions", f"{at} sent a {a.type} order with price {a.price!r}. Limit and stop "
                                 "orders need a price.", f"In my Moonlight strategy, give every {a.type} order a "
                                 "price=.", line)
                elif abs(a.price / self.tick - round(a.price / self.tick)) > 1e-6:
                    self.problem("ticks", f"{at} sent a {a.type} order at {a.price}, which isn't on the "
                                 f"{self.symbol} tick ({self.tick}). The broker may reject or round it.",
                                 f"In my Moonlight strategy, round {a.type} prices to the instrument's tick size "
                                 f"({self.tick} for {self.symbol}).", line, warning=True)
            for name in ("stop_loss_ticks", "take_profit_ticks"):
                v = getattr(a, name)
                if v is None:
                    continue
                if isinstance(v, bool) or not _is_number(v):
                    self.problem("ticks", f"{at} sent {name}={v!r}. It must be a whole number of ticks.",
                                 f"In my Moonlight strategy, set {name} to a whole number of ticks, like 40.", line)
                elif float(v) != int(v):
                    self.problem("ticks", f"{at} sent {name}={v}, which is not a whole number of ticks. It looks "
                                 "like points.", f"In my Moonlight strategy, give {name} in whole ticks, not points "
                                 f"({self.symbol} tick is {self.tick}, so one point is {round(1 / self.tick)} ticks).",
                                 line)
                elif v <= 0:
                    self.problem("ticks", f"{at} sent {name}={v}. It must be a positive whole number of ticks.",
                                 f"In my Moonlight strategy, set {name} to a positive whole number of ticks.", line)
                elif isinstance(v, float):
                    self.problem("ticks", f"{at} sent {name}={v}, a decimal. Ticks are whole numbers; send {int(v)}. "
                                 "If this was meant as points, convert it to ticks.",
                                 f"In my Moonlight strategy, pass {name} as a whole number (int) of ticks.", line,
                                 warning=True)
            if not isinstance(a.tag, str):
                self.problem("actions", f"{at} sent an order with tag {a.tag!r}. A tag is text.",
                             "In my Moonlight strategy, make every order tag a short text label.", line)
            reason = a.reason.strip() if isinstance(a.reason, str) else ""
            if not reason or reason.strip(".…?! ").lower() in ("", "reason", "todo", "tbd", "none", "n/a", "x"):
                self.problem("reasons", f"{at} sent an order without a plain-language reason ({a.reason!r}).",
                             "In my Moonlight strategy, give every Order a short plain-language reason=\"...\" that "
                             "says why it trades.", line)
        elif isinstance(a, Cancel):
            if not isinstance(a.tag, str) or not a.tag.strip():
                self.problem("cancels", f"{at} sent Cancel with tag {a.tag!r}. Cancel(tag) needs the tag the order "
                             "was sent with.", "In my Moonlight strategy, give each order a tag=\"...\" when you send "
                             "it, and cancel it with Cancel(\"that tag\").", line)
        elif isinstance(a, Flatten):
            if not isinstance(a.reason, str):
                self.problem("actions", f"{at} sent Flatten with reason {a.reason!r}. The reason is text.",
                             "In my Moonlight strategy, give Flatten a text reason=\"...\".", line)

    def valid(self, a: Order) -> bool:
        return (a.side in SIDES and isinstance(a.qty, int) and not isinstance(a.qty, bool) and a.qty > 0
                and a.type in ORDER_TYPES and (a.type == "market" or (_is_number(a.price) and a.price > 0)))

    def apply(self, a: Any, index: int, sb: SampleBar) -> None:
        if isinstance(a, Cancel):
            if not isinstance(a.tag, str) or not a.tag.strip():
                return
            pulled = [o for o in self.orders if o.tag == a.tag and o.kind != "flatten"]
            self.orders = [o for o in self.orders if o not in pulled]
            self.counts["cancels"] += 1
            self.sent_signatures.append((index, ("Cancel", a.tag)))
            self.event("cancel", f"Cancel \"{a.tag}\": {len(pulled)} working order(s) pulled"
                       if pulled else f"Cancel \"{a.tag}\": no working order with that tag")
            return
        if isinstance(a, Flatten):
            self.counts["flattens"] += 1
            self.sent_signatures.append((index, ("Flatten",)))
            if self.position == 0:
                self.event("flatten", f"Flatten ({a.reason}): already flat, nothing to do")
                return
            if not any(o.kind == "flatten" for o in self.orders):
                self.orders.append(SimOrder(self.next_id, "flatten", "", 0, "market", None, ""))
                self.next_id += 1
            self.event("flatten", f"Flatten requested: {a.reason}")
            return
        if not isinstance(a, Order) or not self.valid(a):
            return
        sig = ("Order", a.side, a.qty, a.type, a.price, a.stop_loss_ticks, a.take_profit_ticks, a.tag)
        self.sent_signatures.append((index, sig))
        desc = f"{a.side} {a.qty} {a.type}" + (f" at {self.fmt(a.price)}" if a.type != "market" else "")
        if a.stop_loss_ticks or a.take_profit_ticks:
            desc += f", bracket stop {a.stop_loss_ticks or '-'} ticks / target {a.take_profit_ticks or '-'} ticks"
        if a.tag:
            desc += f", tag \"{a.tag}\""
        self.event("order", f"Order {desc}. Reason: {a.reason}")
        refusal = None
        if self.cfg.refuse_first and not self.refused_once:
            self.refused_once = True
            refusal = "the checker refuses one order on purpose, to check the file copes with a refusal"
        elif (a.stop_loss_ticks or a.take_profit_ticks) and not self.cfg.broker_brackets:
            refusal = "this sample slot has no broker brackets; ask ctx.can(\"broker_brackets\") first"
        else:
            fb = self.flat_by_for(sb)
            opening = self.position == 0 or (self.position > 0) == (a.side == "BUY")
            if fb is not None and sb.close_local >= fb and opening:
                refusal = f"past the flat-by time ({fb.strftime('%H:%M')}); orders that open or add are refused"
        if refusal:
            self.counts["refusals"] += 1
            self.event("refusal", f"Refused (simulated): {refusal}.")
            return
        self.counts["orders_sent"] += 1
        self.orders.append(SimOrder(self.next_id, "order", a.side, a.qty, a.type,
                                    float(a.price) if a.type != "market" else None, a.tag,
                                    _int_or_none(a.stop_loss_ticks), _int_or_none(a.take_profit_ticks)))
        self.next_id += 1

    # -- simulated fills ------------------------------------------------------------------
    def process_fills(self, sb: SampleBar) -> None:
        bar = sb.bar
        fb = self.flat_by_for(sb)
        local_start = bar.ts.astimezone(EXCHANGE_TZ)
        if fb is not None and local_start >= fb and self.position != 0:
            side = "SELL" if self.position > 0 else "BUY"
            qty = abs(self.position)
            self.fill(side, qty, bar.open, "Moonlight closed the position at the flat-by time (simulated)")
            self.orders = [o for o in self.orders if o.kind not in ("stop_leg", "target_leg", "flatten")]
        for o in list(self.orders):
            if o not in self.orders:
                continue  # pulled by an earlier fill in this bar
            px = self.trigger_price(o, bar)
            if px is None:
                continue
            self.orders.remove(o)
            if o.kind == "flatten":
                if self.position == 0:
                    continue
                side = "SELL" if self.position > 0 else "BUY"
                self.fill(side, abs(self.position), px, "Flatten")
            else:
                label = {"order": "order", "stop_leg": "bracket stop", "target_leg": "bracket target"}[o.kind]
                self.fill(o.side, o.qty, px, f"{label}" + (f" \"{o.tag}\"" if o.tag else ""))
                if o.kind in ("stop_leg", "target_leg"):
                    self.orders = [x for x in self.orders if x.group != o.group]
                elif o.sl_ticks or o.tp_ticks:
                    self.add_legs(o, px)
            if self.position == 0:
                self.orders = [x for x in self.orders if x.kind not in ("stop_leg", "target_leg")]

    def trigger_price(self, o: SimOrder, bar: Bar) -> float | None:
        if o.kind == "flatten" or o.type == "market":
            return bar.open
        if o.type == "limit":
            if o.side == "BUY" and bar.low <= o.price:
                return min(bar.open, o.price)
            if o.side == "SELL" and bar.high >= o.price:
                return max(bar.open, o.price)
        if o.type == "stop":
            if o.side == "BUY" and bar.high >= o.price:
                return max(bar.open, o.price)
            if o.side == "SELL" and bar.low <= o.price:
                return min(bar.open, o.price)
        return None

    def add_legs(self, parent: SimOrder, fill_px: float) -> None:
        exit_side = "SELL" if parent.side == "BUY" else "BUY"
        sign = 1 if parent.side == "BUY" else -1
        group = parent.id
        if parent.sl_ticks:
            self.orders.append(SimOrder(self.next_id, "stop_leg", exit_side, parent.qty, "stop",
                                        fill_px - sign * parent.sl_ticks * self.tick, parent.tag, group=group))
            self.next_id += 1
        if parent.tp_ticks:
            self.orders.append(SimOrder(self.next_id, "target_leg", exit_side, parent.qty, "limit",
                                        fill_px + sign * parent.tp_ticks * self.tick, parent.tag, group=group))
            self.next_id += 1

    def fill(self, side: str, qty: int, price: float, what: str) -> None:
        signed = qty if side == "BUY" else -qty
        before = self.position
        after = before + signed
        if before == 0 or (before > 0) == (signed > 0):
            total = abs(before) + qty
            self.avg_price = ((self.avg_price or 0.0) * abs(before) + price * qty) / total
        elif after != 0 and (after > 0) != (before > 0):
            self.avg_price = price  # crossed through flat: the new position starts at this price
        self.position = after
        if after == 0:
            self.avg_price = None
        self.counts["fills"] += 1
        now = "flat" if after == 0 else f"{after:+d}"
        self.event("fill", f"Simulated fill: {side} {qty} at {self.fmt(price)} ({what}). Position now {now}.")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _int_or_none(v: Any) -> int | None:
    return int(v) if _is_number(v) and v > 0 and float(v) == int(v) else None


def _json_ok(k: Any, v: Any) -> bool:
    try:
        json.dumps({k: v})
        return True
    except (TypeError, ValueError):
        return False


def run_one(cfg: RunConfig, bars: list[SampleBar], load_module, path: str, src_lines: list[str],
            call_guard) -> Simulator:
    sim = Simulator(cfg, bars, load_module, path, src_lines, call_guard)
    sim.run()
    return sim
