"""The Moonlight strategy interface, contract v0.2.

This module is the one shared definition of what a strategy file receives and returns.
The checker, the examples and a trader's AI all use these names.

How a strategy gets these names
-------------------------------
A strategy file does not need to import anything to use ``Order``, ``Flatten`` and
``Cancel``: Moonlight puts them in the strategy module's namespace before running it,
and so does this kit's checker. That is the form the contract and the canonical prompt
show, and the recommended one.

Importing them also works on your own computer::

    from moonlight_strategies import Order, Flatten, Cancel

The checker accepts that import (only these interface names, from this package) and
shows a warning, because the strategy file then needs this kit installed to run
outside Moonlight's runtime. It is still the same three classes.

Contract v0.2 in one paragraph
------------------------------
A strategy is a single Python file. It declares ``NAME``, ``SYMBOL`` and ``TIMEFRAME``
at the top and defines ``on_bar(bar, ctx)``; ``on_start(ctx)`` and ``on_stop(ctx)`` are
optional. ``on_bar`` returns ``None``, one action, or a list of actions. The strategy
decides WHAT and WHEN; Moonlight decides HOW MUCH and WHETHER.

One copy per slot
-----------------
- ``ctx.position`` is the position in this slot only.
- The code must not assume it is the only strategy running on the account.
- A strategy applied to another slot is a separate copy of the file, labelled as a copy,
  and checked again for that slot. Copies share no code and no state.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, Union, runtime_checkable

__all__ = [
    "Bar",
    "Order",
    "Flatten",
    "Cancel",
    "Working",
    "Context",
    "Action",
    "SIDES",
    "ORDER_TYPES",
    "BAR_FIELDS",
    "CTX_FIELDS",
    "STATE_LIMIT_BYTES",
]

SIDES = ("BUY", "SELL")
ORDER_TYPES = ("market", "limit", "stop")
BAR_FIELDS = ("symbol", "ts", "open", "high", "low", "close", "volume")
CTX_FIELDS = (
    "position", "avg_price", "balance", "symbol", "working", "state",
    "session", "new_session", "local_time", "flat_by", "can", "log",
)
WORKING_FIELDS = ("tag", "side", "qty", "type", "price")
STATE_LIMIT_BYTES = 64 * 1024


@dataclass(frozen=True)
class Bar:
    """One closed bar. Closed bars only, in order, never repeated, never partial.

    ``ts`` is a timezone-aware UTC datetime. (This kit's replay stamps each bar with its
    start time; the contract says UTC but not start or end.)
    """

    symbol: str
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


def _caller_line() -> tuple[str, int] | None:
    # frame 0: this function, 1: __post_init__, 2: dataclass __init__, 3: the caller.
    try:
        frame = sys._getframe(3)
    except ValueError:  # pragma: no cover
        return None
    return (frame.f_code.co_filename, frame.f_lineno)


@dataclass(frozen=True)
class Order:
    """Ask Moonlight for an order.

    - ``side``: ``"BUY"`` or ``"SELL"``.
    - ``qty``: a whole positive number of contracts. It is a request; Moonlight may
      reduce it or refuse the order.
    - ``type``: ``"market"``, ``"limit"`` or ``"stop"``. Limit and stop orders need ``price``.
    - ``stop_loss_ticks`` / ``take_profit_ticks``: whole ticks from the fill, NOT points.
      On MNQ (tick 0.25) ``stop_loss_ticks=80`` is 20 points. Brackets are placed at the
      broker and survive a disconnect; ask ``ctx.can("broker_brackets")`` first.
    - ``tag``: your own label for the order; ``Cancel(tag)`` pulls it.
    - ``reason``: plain language, shown in the trader's log. Every order needs one.

    The class does not validate on creation; the checker (and Moonlight) check what
    ``on_bar`` returns and explain any problem.
    """

    side: str
    qty: int
    type: str = "market"
    price: float | None = None
    stop_loss_ticks: int | None = None
    take_profit_ticks: int | None = None
    tag: str = ""
    reason: str = ""
    _origin: tuple[str, int] | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_origin", _caller_line())


@dataclass(frozen=True)
class Flatten:
    """Close this slot's position, whatever size it currently is."""

    reason: str = ""
    _origin: tuple[str, int] | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_origin", _caller_line())


@dataclass(frozen=True)
class Cancel:
    """Pull working orders that carry this tag. Cancelling is by tag, never by broker ID."""

    tag: str
    _origin: tuple[str, int] | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_origin", _caller_line())


Action = Union[Order, Flatten, Cancel]


@dataclass(frozen=True)
class Working:
    """An order resting at the broker for this slot, as seen in ``ctx.working``."""

    tag: str
    side: str
    qty: int
    type: str
    price: float | None


@runtime_checkable
class Context(Protocol):
    """What Moonlight provides as ``ctx`` on every call. Read it; don't assign to it.

    Account and position (this slot only):

    - ``position: int`` signed contracts in this slot, negative for short, 0 when flat.
    - ``avg_price: float | None`` average entry price of the open position (None when flat).
    - ``balance: float`` the balance the firm or broker reports.
    - ``symbol: str`` the instrument this slot trades.
    - ``working: list[Working]`` orders resting at the broker, each with
      ``.tag .side .qty .type .price``.

    Memory:

    - ``state: dict`` survives restarts. JSON-serializable, 64 KB max. Use it for
      anything that must outlive a restart: "already traded today", which leg of a
      scale-in you are in. Module-level variables do not survive a restart.

    Session (the strategy is informed; Moonlight stays authoritative):

    - ``session: str`` ``"rth"``, ``"overnight"`` or ``"closed"``.
    - ``new_session: bool`` True on the first bar of a session.
    - ``local_time: datetime`` exchange-local time, timezone-aware. In this kit's replay
      it is the bar's close time.
    - ``flat_by: datetime | None`` when the firm or broker requires this slot flat for
      the current trading day, as a timezone-aware exchange-local datetime, or None.
      (The contract names the field but not its type; this kit uses a datetime so that
      ``ctx.local_time >= ctx.flat_by`` and ``ctx.flat_by - ctx.local_time`` both work.)

    Capabilities and logging:

    - ``can(name) -> bool`` asks what this account can do at runtime, e.g.
      ``ctx.can("broker_brackets")``. Capabilities are asked, not declared.
    - ``log(message) -> None`` writes a line to the trader's log.
    """

    position: int
    avg_price: float | None
    balance: float
    symbol: str
    working: list[Working]
    state: dict[str, Any]
    session: str
    new_session: bool
    local_time: datetime
    flat_by: datetime | None

    def can(self, capability: str) -> bool: ...

    def log(self, message: str) -> None: ...
