"""Each check, with passing and failing cases. Static checks only (replay off) for speed."""

import pytest

from conftest import HEADER, VALID
from moonlight_strategies.checker import check_file


def run(write, src, replay=False):
    return check_file(write(src), replay=replay)


def fails(report, check):
    return [p for p in report.failures if p.check == check]


def warns(report, check):
    return [p for p in report.warnings if p.check == check]


def test_valid_file_passes_static(write):
    r = run(write, VALID)
    assert r.status == "passed" and not r.failures and not r.warnings


# -- file ------------------------------------------------------------------------------

def test_syntax_error_fails_with_line(write):
    r = run(write, HEADER + "def on_bar(bar, ctx)\n    return None\n")
    (p,) = fails(r, "file")
    assert p.line == 4 and p.message.startswith("Line 4 has a Python syntax error")


def test_non_py_file_fails(write):
    r = check_file(write(VALID, "strategy.txt"), replay=False)
    assert fails(r, "file")


def test_missing_file_and_folder_not_checked(tmp_path):
    assert check_file(tmp_path / "nope.py").status == "not_checked"
    assert check_file(tmp_path).status == "not_checked"
    assert check_file(tmp_path).exit_code == 2


# -- declarations ---------------------------------------------------------------------------

@pytest.mark.parametrize("decl", ["NAME", "SYMBOL", "TIMEFRAME"])
def test_missing_declaration_fails(write, decl):
    src = "\n".join(line for line in VALID.splitlines() if not line.startswith(decl + " ="))
    (p,) = fails(run(write, src), "declarations")
    assert p.message == f"The file doesn't declare {decl} at the top."


def test_empty_or_non_text_declaration_fails(write):
    r = run(write, VALID.replace('SYMBOL = "MNQ"', 'SYMBOL = ""').replace('TIMEFRAME = "1m"', "TIMEFRAME = 1"))
    msgs = [p.message for p in fails(r, "declarations")]
    assert "Line 2 declares SYMBOL as empty text." in msgs
    assert "Line 3 sets TIMEFRAME to something that isn't plain text." in msgs


def test_unrecognised_timeframe_warns(write):
    r = run(write, VALID.replace('"1m"', '"tick"'))
    assert r.status == "passed" and warns(r, "declarations")


def test_declarations_reported(write):
    r = run(write, VALID)
    assert (r.name, r.symbol, r.timeframe) == ("Test strategy", "MNQ", "1m")


# -- functions ------------------------------------------------------------------------------

def test_missing_on_bar_fails(write):
    (p,) = fails(run(write, HEADER + "def on_tick_x(bar, ctx):\n    return None\n"), "functions")
    assert p.message == "The file has no on_bar(bar, ctx) function."


@pytest.mark.parametrize("sig", ["def on_bar(bar):", "def on_bar(bar, ctx, extra):", "def on_bar(*args):",
                                 "async def on_bar(bar, ctx):"])
def test_wrong_on_bar_signature_fails(write, sig):
    assert fails(run(write, HEADER + sig + "\n    return None\n"), "functions")


def test_on_start_on_stop_valid_and_invalid(write):
    ok = VALID + "\ndef on_start(ctx):\n    ctx.log('start')\n\ndef on_stop(ctx):\n    pass\n"
    assert run(write, ok).status == "passed"
    bad = VALID + "\ndef on_start():\n    pass\n\ndef on_stop(ctx, x):\n    pass\n"
    assert len(fails(run(write, bad), "functions")) == 2


def test_yield_in_on_bar_fails(write):
    assert fails(run(write, HEADER + "def on_bar(bar, ctx):\n    yield None\n"), "functions")


# -- imports --------------------------------------------------------------------------------

def test_allowed_imports_pass(write):
    src = "import math, statistics, json\nfrom collections import deque\nimport numpy as np\nimport pandas as pd\n"
    assert run(write, src + VALID).status == "passed"


def test_unavailable_import_named_exactly(write):
    src = HEADER + "\n" * 8 + "from sklearn.linear_model import LinearRegression\n" + VALID[len(HEADER):]
    (p,) = fails(run(write, src), "imports")
    assert p.line == 12
    assert p.message == ("Line 12 imports sklearn, which Moonlight doesn't include. Allowed: the Python standard "
                         "library, numpy, pandas.")
    assert p.paste == "Rewrite this strategy without scikit-learn, or precompute the model's output."


@pytest.mark.parametrize("mod", ["talib", "scipy", "yfinance", "torch"])
def test_other_third_party_imports_fail(write, mod):
    (p,) = fails(run(write, f"import {mod}\n" + VALID), "imports")
    assert f"imports {mod}, which Moonlight doesn't include" in p.message


def test_relative_and_dynamic_imports_fail(write):
    assert fails(run(write, "from . import helpers\n" + VALID), "imports")
    assert fails(run(write, "import importlib\nm = importlib.import_module(NAME)\n" + VALID), "imports")
    assert fails(run(write, "x = __import__('sklearn')\n" + VALID), "imports")


def test_importing_interface_from_kit_is_accepted_with_warning(write):
    r = run(write, "from moonlight_strategies import Order, Flatten, Cancel\n" + VALID)
    assert r.status == "passed" and warns(r, "imports")
    r = run(write, "from moonlight_strategies.checker import check_file\n" + VALID)
    assert fails(r, "imports")


# -- io: files, network, programs, broker calls ------------------------------------------------

@pytest.mark.parametrize("line", [
    "import socket", "import urllib.request", "from http import client", "import subprocess",
    "import shutil", "import sqlite3", "import ftplib",
])
def test_network_process_file_modules_fail(write, line):
    assert fails(run(write, line + "\n" + VALID), "io")


@pytest.mark.parametrize("code", [
    "open('levels.csv').read()",
    "import os\nos.system('ls')",
    "import os\nos.remove('x')",
    "import os\nos.path.exists('x')",
    "from pathlib import Path\nPath('x').write_text('y')",
    "from pathlib import Path\nPath('x').read_text()",
    "import pandas as pd\npd.read_csv('bars.csv')",
    "import pandas as pd\npd.DataFrame().to_csv('out.csv')",
    "import numpy as np\nnp.save('x.npy', np.zeros(1))",
    "import logging\nlogging.basicConfig(filename='log.txt')",
    "client = None\nclient.place_order('MNQ', 1)",
    "input('qty?')",
])
def test_file_network_and_broker_calls_fail(write, code):
    assert fails(run(write, code + "\n" + VALID), "io"), code


def test_harmless_lookalikes_pass(write):
    src = VALID + "\ndef helper(bar, ctx):\n    text = 'a,b'.replace(',', ';')\n    o = bar.open\n" \
                  "    import pandas as pd\n    s = pd.Series([1]).to_csv()\n    return o\n"
    assert run(write, src).status == "passed"


def test_print_sleep_clock_env_warn_only(write):
    src = "import time, os\nfrom datetime import datetime\n" + VALID + \
          "\ndef on_start(ctx):\n    print('hi')\n    time.sleep(0)\n    datetime.now()\n    os.getenv('X')\n"
    r = run(write, src)
    assert r.status == "passed"
    assert len(warns(r, "io")) == 4


# -- names ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "# for my Topstep combine", "# TopstepX rules", "# AMP account", "# runs on Tradovate",
    "# Rithmic feed", "# Lucid flex account", "# Apex rules", "# my tastytrade account",
    "# Tradeify funded", "# MyFundedFutures", "# FundedNext", "# Bulenox", "# Take Profit Trader",
    "# Elite Trader Funding", "# NinjaTrader", "# ProjectX api", "# Interactive Brokers", "# CQG",
    'NOTE = "amp futures account"', "topstep_max_loss = 1000",
])
def test_firm_and_broker_names_fail(write, text):
    (p,) = fails(run(write, VALID + text + "\n"), "names")
    assert "must not name an account, broker or prop firm" in p.message


@pytest.mark.parametrize("text", [
    "# amplitude of the swing; timestamp; example; clamp", "# the apex of the move", "# a lucid explanation",
    "# take profit at the target", "amp = 3  # amplitude", "# prop firm or broker rules apply",
    "# project the next bar", "stamp = 'example'",
])
def test_ordinary_words_do_not_trip_names(write, text):
    r = run(write, VALID + text + "\n")
    assert not fails(r, "names"), text


def test_account_variable_fails_and_venue_warns(write):
    assert fails(run(write, VALID + 'ACCOUNT = "50K-123"\n'), "names")
    r = run(write, VALID + "# CME micro contract\n")
    assert r.status == "passed" and warns(r, "names")


# -- bar and ctx fields ------------------------------------------------------------------------

@pytest.mark.parametrize("code,check", [
    ("x = bar.timestamp", "fields"), ("x = bar['close']", "fields"), ("x = ctx.params", "fields"),
    ("x = ctx.account_id", "fields"), ("ctx.buy(1)", "fields"), ("ctx.position = 1", "fields"),
])
def test_unknown_fields_fail(write, code, check):
    src = HEADER + f"def on_bar(bar, ctx):\n    {code}\n    return None\n"
    assert fails(run(write, src), check), code


def test_known_fields_pass(write):
    src = HEADER + ("def on_bar(bar, ctx):\n    x = (bar.symbol, bar.ts, bar.open, bar.high, bar.low, bar.close, "
                    "bar.volume, ctx.position, ctx.avg_price, ctx.balance, ctx.symbol, ctx.working, ctx.state, "
                    "ctx.session, ctx.new_session, ctx.local_time, ctx.flat_by, ctx.can('broker_brackets'))\n"
                    "    ctx.log('x')\n    return None\n")
    assert run(write, src).status == "passed"


def test_unknown_capability_warns(write):
    r = run(write, HEADER + "def on_bar(bar, ctx):\n    ctx.can('trailing_stops')\n    return None\n")
    assert r.status == "passed" and warns(r, "fields")


# -- actions --------------------------------------------------------------------------------

def body(ret):
    return HEADER + f"def on_bar(bar, ctx):\n    return {ret}\n"


@pytest.mark.parametrize("ret", [
    'Order("buy", 1, reason="Test entry now")', 'Order(0, 1, reason="Test entry now")',
    'Order("BUY", 0, reason="Test entry now")', 'Order("BUY", 1.5, reason="Test entry now")',
    'Order("BUY", True, reason="Test entry now")', 'Order("BUY", 1, type="MARKET", reason="Test entry now")',
    'Order("BUY", 1, type="trailing", reason="Test entry now")', 'Order("BUY", 1, type="limit", reason="Test entry")',
    'Order("BUY", 1, "stop", reason="Test entry now")', 'Order("BUY", 1, quantity=2, reason="Test entry now")',
    'Order("BUY", reason="Test entry now")', '"BUY"', '{"side": "BUY"}', '(Flatten(reason="a b"), None)',
])
def test_bad_actions_fail(write, ret):
    assert fails(run(write, body(ret)), "actions"), ret


@pytest.mark.parametrize("ret", [
    'None', 'Order("SELL", 2, reason="Test entry now")', 'Order("BUY", 1, type="limit", price=100.25, reason="a b")',
    'Order("BUY", 1, "stop", 101.0, reason="Stop entry above")', '[Cancel("t"), Flatten(reason="Close it now")]',
    '[]',
])
def test_good_actions_pass(write, ret):
    assert run(write, body(ret)).status == "passed", ret


def test_redefining_order_fails(write):
    assert fails(run(write, "class Order:\n    pass\n" + VALID), "actions")


def test_brackets_without_asking_can_warns(write):
    r = run(write, body('Order("BUY", 1, stop_loss_ticks=40, reason="Test entry now")'))
    assert r.status == "passed" and warns(r, "actions")


# -- reasons --------------------------------------------------------------------------------

@pytest.mark.parametrize("ret", ['Order("BUY", 1)', 'Order("BUY", 1, reason="")', 'Order("BUY", 1, reason="...")',
                                 'Order("BUY", 1, reason="  ")'])
def test_missing_or_placeholder_reason_fails(write, ret):
    assert fails(run(write, body(ret)), "reasons"), ret


def test_reason_from_expression_passes_and_one_word_warns(write):
    assert run(write, body('Order("BUY", 1, reason=f"Close {bar.close} broke out")')).status == "passed"
    r = run(write, body('Order("BUY", 1, reason="entry")'))
    assert r.status == "passed" and warns(r, "reasons")


def test_flatten_without_reason_warns(write):
    r = run(write, body("Flatten()"))
    assert r.status == "passed" and warns(r, "reasons")


# -- ticks ----------------------------------------------------------------------------------

def brk(kw):
    return HEADER + ("def on_bar(bar, ctx):\n    if ctx.can('broker_brackets'):\n"
                     f"        return Order('BUY', 1, {kw}, reason='Test entry now')\n")


@pytest.mark.parametrize("kw", ["stop_loss_ticks=2.5", "take_profit_ticks=7.5", "stop_loss_ticks=0",
                                "stop_loss_ticks=-4", "stop_loss_ticks='40'"])
def test_non_whole_ticks_fail(write, kw):
    (p,) = fails(run(write, brk(kw)), "ticks")
    if "." in kw:
        assert "looks like points" in p.message


@pytest.mark.parametrize("kw", ["stop_loss_ticks=40.0", "stop_loss_ticks=STOP_POINTS",
                                "stop_loss_ticks=risk / 0.25"])
def test_points_looking_ticks_warn(write, kw):
    r = run(write, "STOP_POINTS = 10\nrisk = 10\n" + brk(kw))
    assert r.status == "passed" and warns(r, "ticks"), kw


def test_whole_ticks_pass(write):
    assert run(write, "STOP_TICKS = 40\n" + brk("stop_loss_ticks=STOP_TICKS, take_profit_ticks=80")).status == "passed"


# -- state ----------------------------------------------------------------------------------

def test_module_variable_state_warns(write):
    src = HEADER + "traded = {}\n\ndef on_bar(bar, ctx):\n    traded['today'] = True\n    return None\n"
    (p,) = warns(run(write, src), "state")
    assert "module variable traded" in p.message


def test_global_statement_warns(write):
    src = HEADER + "count = 0\n\ndef on_bar(bar, ctx):\n    global count\n    count += 1\n    return None\n"
    assert warns(run(write, src), "state")


def test_ctx_state_and_rolling_window_do_not_warn(write):
    src = "from collections import deque\n" + HEADER + (
        "window = deque(maxlen=20)\nLEVELS = [1, 2]\n\ndef on_bar(bar, ctx):\n    window.append(bar.close)\n"
        "    ctx.state['traded'] = True\n    x = LEVELS[0]\n    return None\n")
    r = run(write, src)
    assert r.status == "passed" and not r.warnings


def test_replacing_ctx_state_warns(write):
    assert warns(run(write, HEADER + "def on_bar(bar, ctx):\n    ctx.state = {}\n    return None\n"), "state")


# -- cancels --------------------------------------------------------------------------------

@pytest.mark.parametrize("ret", ["Cancel()", 'Cancel("")', "Cancel(None)", 'Cancel(tag="  ")'])
def test_cancel_without_tag_fails(write, ret):
    assert fails(run(write, body(ret)), "cancels"), ret


def test_cancel_with_tag_passes(write):
    assert run(write, body('Cancel("entry")')).status == "passed"
    assert run(write, "TAG = 'x'\n" + body("Cancel(TAG)")).status == "passed"


# -- version --------------------------------------------------------------------------------

@pytest.mark.parametrize("src", [
    "class Strategy:\n    def on_bar_close(self, bar):\n        return MarketOrder('BUY', 1)\n",
    HEADER + "def on_bar_close(bar, ctx):\n    return None\n",
    HEADER + "def on_bar(bar, ctx):\n    return MarketOrder('BUY', 1)\n",
    HEADER + "def on_bar(bar, ctx):\n    return Order('BUY', 1, stop_loss=20, reason='Test entry now')\n",
    HEADER + "def on_bar(bar, ctx):\n    x = ctx.params['len']\n    return None\n",
    HEADER + "def on_bar(self, bar):\n    return None\n",
])
def test_older_format_flagged(write, src):
    r = run(write, src)
    assert r.status == "failed" and r.older_format


def test_current_format_not_flagged(write):
    r = run(write, VALID)
    assert not r.older_format
