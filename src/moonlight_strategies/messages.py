"""Wording for the checker's results. One place, so the messages stay consistent.

Every problem says what is wrong and where, why the contract needs it, and gives a ready
request the trader can paste to their AI. The checker never changes the file itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .prompt import CONTRACT_VERSION

PASSED = f"This file meets the Moonlight contract {CONTRACT_VERSION}. Paste it into Moonlight."
FAILED = f"This file does not meet the Moonlight contract {CONTRACT_VERSION} yet."
OLDER_FORMAT = "This strategy was written for an older Moonlight format. Copy this prompt to your AI to update it."
NOT_CHECKED = "The checker could not finish checking this file."
REPLAY_LABEL = "Simulated fills, for checking the file only. Not a market result."
ALLOWED_IMPORTS = "Allowed: the Python standard library, numpy, pandas."
PASTE_LABEL = "Paste this to your AI:"

# (check id, what was checked). The order is the order shown in the report.
CHECKS: list[tuple[str, str]] = [
    ("file", "One Python file that Python can read"),
    ("declarations", "NAME, SYMBOL and TIMEFRAME declared as non-empty text"),
    ("functions", "on_bar(bar, ctx) defined; on_start(ctx) and on_stop(ctx) valid where present"),
    ("imports", "Imports limited to the Python standard library, numpy and pandas"),
    ("io", "No file reads or writes, network calls, other programs, or broker calls"),
    ("names", "No account, broker or prop firm named"),
    ("fields", "Uses only the bar and ctx fields Moonlight provides"),
    ("actions", "Returns Order, Flatten, Cancel or None, or a list of them; side BUY or SELL; "
                "whole positive qty; market, limit or stop; a price on limit and stop orders"),
    ("reasons", "Every order has a plain-language reason"),
    ("ticks", "Stops and targets in whole ticks"),
    ("state", "Anything that must survive a restart kept in ctx.state"),
    ("cancels", "Cancels use a tag"),
    ("replay", "Replay of synthetic sample bars without crashing: warm-up bars, a restart "
               "with ctx.state restored, a refused order"),
    ("version", "Contract version, judged by what the file uses"),
]
CHECK_IDS = [c for c, _ in CHECKS]

WHY = {
    "file": "Moonlight runs exactly one Python file per slot; it can't run a file Python can't read.",
    "declarations": "Moonlight reads NAME, SYMBOL and TIMEFRAME to show the strategy, check the slot can "
                    "trade that instrument, and feed bars of that size. Choosing them is a market opinion, "
                    "so Moonlight never picks them for you.",
    "functions": "Moonlight calls on_bar(bar, ctx) once per closed bar, and on_start(ctx) / on_stop(ctx) "
                 "when the slot starts and stops. Nothing else is called.",
    "imports": "Moonlight bundles only the Python standard library, numpy and pandas, and installs nothing "
               "while running (contract: package allowlist).",
    "io": "A strategy only decides what and when. Moonlight places every order, talks to the broker, and "
          "keeps the strategy file on the trader's computer; a strategy may not read or write files, use "
          "the network, start programs or call a broker.",
    "names": "One strategy file must run unchanged on any account. Firm and broker rules are applied by "
             "Moonlight, not written into the strategy, so the file must not name an account, broker, "
             "prop firm or venue.",
    "fields": "Moonlight hands the strategy exactly the bar and ctx fields in the contract; anything else "
              "doesn't exist when it runs.",
    "actions": "Moonlight only understands Order, Flatten and Cancel (or None, or a list of them), with "
               "side BUY or SELL, a whole number of contracts, and an order type of market, limit or stop.",
    "reasons": "Every order's reason appears in the trader's log; it is how the trader knows why the "
               "strategy traded.",
    "ticks": "Stops and targets are placed in ticks, not points. On MNQ 20 points is 80 ticks; a value in "
             "the wrong unit puts the stop in the wrong place on a real account.",
    "state": "Module-level variables reset whenever Moonlight restarts the strategy. Warm-up bars rebuild "
             "indicators, but not facts like \"already traded today\". ctx.state survives restarts; it "
             "must be JSON-serializable and at most 64 KB.",
    "cancels": "Cancel works by tag, so the strategy never tracks broker order IDs. A cancel with no tag "
               "can't pull anything.",
    "replay": "A strategy that crashes stops trading for that slot. Moonlight delivers warm-up bars on "
              "startup, restarts strategies, and may reduce or refuse any order; the file has to cope.",
    "version": "Moonlight runs files written to the current contract. Older names no longer exist.",
}


@dataclass
class Problem:
    """A failed check (or a warning when ``warning`` is True)."""

    check: str
    message: str  # what is wrong, including where (line)
    paste: str  # the fix request for the trader's AI
    line: int | None = None
    why: str = ""
    warning: bool = False
    older_format: bool = False

    def __post_init__(self) -> None:
        if not self.why:
            self.why = WHY.get(self.check, "")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Problem":
        return cls(**{k: d[k] for k in ("check", "message", "paste", "line", "why", "warning", "older_format") if k in d})


def at(line: int | None) -> str:
    return f"Line {line}" if line else "The file"


# Friendly package names for the import message.
PACKAGE_NAMES = {
    "sklearn": "scikit-learn", "talib": "ta-lib", "cv2": "OpenCV", "yfinance": "yfinance",
    "scipy": "scipy", "statsmodels": "statsmodels", "torch": "PyTorch", "tensorflow": "TensorFlow",
    "ta": "the ta package", "pandas_ta": "pandas-ta", "requests": "requests", "matplotlib": "matplotlib",
}


def import_fix(module: str) -> str:
    name = PACKAGE_NAMES.get(module, module)
    if module in ("sklearn", "torch", "tensorflow", "xgboost", "lightgbm", "keras", "statsmodels"):
        return f"Rewrite this strategy without {name}, or precompute the model's output."
    if module in ("talib", "ta", "pandas_ta", "tulipy", "finta"):
        return (f"Rewrite this strategy without {name}. Compute the indicators yourself with plain Python, "
                "numpy or pandas.")
    if module in ("requests", "httpx", "aiohttp", "websocket", "websockets", "urllib3"):
        return (f"Rewrite this strategy without {name} and without any network access. It should only use the "
                "bars and ctx Moonlight hands it.")
    if module == "scipy":
        return "Rewrite this strategy without scipy. Use plain Python, numpy or pandas instead."
    return f"Rewrite this strategy without {name}. Use only the Python standard library, numpy and pandas."
