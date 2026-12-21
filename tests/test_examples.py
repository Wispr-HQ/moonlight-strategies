import re

import pytest

from conftest import EXAMPLES, ROOT
from moonlight_strategies.checker import check_file

NAMES = {p.stem for p in EXAMPLES}


def test_all_five_examples_present():
    assert NAMES == {"first_demo_trade", "brackets_or_own_stop", "state_across_restarts", "session_flat_by",
                     "copy_for_second_slot"}


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_passes_without_warnings(path):
    r = check_file(path)
    assert r.status == "passed", [p.message for p in r.problems]
    assert r.exit_code == 0
    assert not r.warnings, [p.message for p in r.warnings]
    for run in r.replay["runs"]:
        assert not run["crashed"]
        assert run["counts"]["orders_sent"] > 0 and run["counts"]["refusals"] >= 1


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_text_rules(path):
    text = path.read_text("utf-8")
    assert "Where this loses money" in text
    assert "contract" in text.lower()
    lowered = text.lower().replace("take_profit_ticks", "")
    for banned in ("profit", "win rate", "win-rate", "equity", "income", "returns of", "return of", "p&l", "pnl"):
        assert banned not in lowered, (path.name, banned)
    assert not re.search(r"\d\s*%", text), path.name  # no percentage figures


def test_first_demo_trade_uses_brackets_in_ticks_and_can():
    t = (ROOT / "examples/first_demo_trade.py").read_text()
    assert 'ctx.can("broker_brackets")' in t and "stop_loss_ticks=STOP_TICKS" in t


def test_state_example_uses_ctx_state_not_module_variables():
    t = (ROOT / "examples/state_across_restarts.py").read_text()
    assert 'ctx.state' in t and "global " not in t


def test_flat_by_example_uses_flat_by_and_cancel():
    t = (ROOT / "examples/session_flat_by.py").read_text()
    assert "ctx.flat_by" in t and "Cancel(TAG)" in t


def test_copy_is_labelled_and_targets_another_slot():
    copy = (ROOT / "examples/copy_for_second_slot.py").read_text()
    orig = (ROOT / "examples/brackets_or_own_stop.py").read_text()
    assert copy.lstrip('"').startswith("COPY for a second slot")
    assert "one copy of a strategy per slot" in copy
    sym = lambda t: re.search(r'^SYMBOL = "(.*)"', t, re.M).group(1)  # noqa: E731
    tf = lambda t: re.search(r'^TIMEFRAME = "(.*)"', t, re.M).group(1)  # noqa: E731
    assert (sym(copy), tf(copy)) != (sym(orig), tf(orig))
    assert "(copy" in re.search(r'^NAME = "(.*)"', copy, re.M).group(1)
