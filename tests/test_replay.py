"""The replay: warm-up, restart with ctx.state restored, refused order, crashes, guard."""

import importlib.util

import pytest

from conftest import HEADER, VALID, strategy
from moonlight_strategies.checker import check_file
from moonlight_strategies.sample_bars import generate


def events(report, run=0, kind=None):
    evs = report.replay["runs"][run]["events"]
    return [e for e in evs if kind is None or e["kind"] == kind]


def fails(report, check):
    return [p for p in report.failures if p.check == check]


def test_valid_file_replays_both_runs(write):
    r = check_file(write(VALID))
    assert r.status == "passed", [p.message for p in r.problems]
    labels = [run["label"] for run in r.replay["runs"]]
    assert labels == ["Run 1: broker brackets available, flat-by 15:10 exchange time",
                      "Run 2: no broker brackets, no flat-by time"]


def test_names_are_injected_without_import_and_import_also_works(write):
    assert check_file(write(VALID)).status == "passed"
    r = check_file(write("from moonlight_strategies import Order, Flatten, Cancel\n" + VALID))
    assert r.status == "passed"
    assert r.replay["runs"][0]["counts"]["orders_sent"] > 0


def test_warmup_bars_delivered_and_their_actions_not_sent(write):
    src = strategy('''
        def on_bar(bar, ctx):
            if ctx.position == 0 and not ctx.working:
                return Order("BUY", 1, reason="Buy whenever flat, for the test")
            return Flatten(reason="Close on the next bar, for the test")
    ''')
    r = check_file(write(src))
    c = r.replay["runs"][0]["counts"]
    assert c["warmup_bars"] == 120  # 60 at start + 60 after the restart
    assert c["returned_in_warmup"] > 0
    first_live = generate("MNQ", "1m")[60].bar.ts.strftime("%Y-%m-%d %H:%M UTC")
    assert events(r, 0, "order")[0]["ts"] == first_live


def test_no_action_returned_on_warmup_bars_is_sent(write):
    # Moonlight runs a strategy on warm-up bars, but none of the orders (or other actions) it
    # returns on warm-up bars are sent. This file returns actions only on the first warm-up bars.
    first_live = generate("MNQ", "1m")[60].bar.ts
    src = strategy(f'''
        import datetime

        FIRST_LIVE = datetime.datetime.fromisoformat("{first_live.isoformat()}")

        def on_bar(bar, ctx):
            if bar.ts < FIRST_LIVE:
                return [Order("BUY", 1, tag="w", reason="Warm-up order, for the test"),
                        Order("SELL", 1, type="limit", price=bar.close + 10, tag="w2",
                              reason="Warm-up limit, for the test"),
                        Cancel("w2"),
                        Flatten(reason="Warm-up flatten, for the test")]
            return None
    ''')
    r = check_file(write(src))
    for run in r.replay["runs"]:
        c = run["counts"]
        assert c["warmup_bars"] == 120
        assert c["returned_in_warmup"] == 60 * 4
        assert (c["orders_sent"], c["cancels"], c["flattens"], c["fills"]) == (0, 0, 0, 0)
        assert not [e for e in run["events"] if e["kind"] in ("order", "fill", "cancel", "flatten", "refusal")]


def test_restart_restores_state_and_resets_module_variables(write):
    src = strategy('''
        seen = []

        def on_start(ctx):
            ctx.log(f"start state_n={ctx.state.get('n', 0)} module_n={len(seen)}")

        def on_bar(bar, ctx):
            seen.append(1)
            ctx.state["n"] = ctx.state.get("n", 0) + 1
            return None
    ''')
    r = check_file(write(src))
    logs = [e["text"] for e in events(r, 0, "log")]
    assert logs[0] == "ctx.log: start state_n=0 module_n=0"
    after = logs[1]
    n = int(after.split("state_n=")[1].split()[0])
    assert n > 1000 and after.endswith("module_n=0")
    assert events(r, 0, "restart")
    assert r.replay["runs"][0]["restart_at"] == "2025-06-10 16:00 UTC"


def test_one_order_is_refused_and_file_copes(write):
    r = check_file(write(VALID))
    for run in (0, 1):
        refusals = [e["text"] for e in events(r, run, "refusal")]
        assert refusals[0] == ("Refused (simulated): the checker refuses one order on purpose, to check the file "
                               "copes with a refusal.")
        assert r.replay["runs"][run]["counts"]["fills"] > 0


def test_assuming_a_fill_crashes_on_the_refused_order(write):
    src = strategy('''
        def on_bar(bar, ctx):
            if ctx.state.get("sent"):
                stop = ctx.avg_price - 10
                return None
            ctx.state["sent"] = True
            return Order("BUY", 1, reason="Buy once, then assume it filled")
    ''')
    r = check_file(write(src))
    (p,) = fails(r, "replay")
    # ctx.state["sent"] is set on a warm-up bar, where actions are never sent: the next bar crashes.
    assert p.line == 7 and "TypeError" in p.message


def test_crash_after_restart_from_json_keys(write):
    src = strategy('''
        def on_bar(bar, ctx):
            seen = ctx.state.setdefault("seen", {})
            if not seen:
                seen[1] = bar.close
            first = seen[1]
            return None
    ''')
    r = check_file(write(src))
    (p,) = fails(r, "replay")
    assert p.line == 9 and "KeyError" in p.message and "after the simulated restart" in p.message
    assert "keys are text" in p.message


def test_crash_while_loading(write):
    (p,) = fails(check_file(write(VALID + "x = 1 / 0\n")), "replay")
    assert "ZeroDivisionError" in p.message and "while loading the file" in p.message


def test_infinite_loop_times_out(write):
    src = HEADER + "def on_bar(bar, ctx):\n    while True:\n        pass\n"
    r = check_file(write(src), timeout=3)
    (p,) = fails(r, "replay")
    assert p.message.startswith("The file didn't finish the replay within 3 seconds.")


def test_sys_exit_does_not_kill_checker(write):
    src = "import sys\n" + HEADER + "def on_bar(bar, ctx):\n    sys.exit(0)\n"
    (p,) = fails(check_file(write(src)), "replay")
    assert "SystemExit" in p.message


def test_state_must_be_json(write):
    src = HEADER + "def on_bar(bar, ctx):\n    ctx.state['day'] = bar.ts\n    return None\n"
    (p,) = fails(check_file(write(src)), "state")
    assert "isn't JSON-serializable (key 'day')" in p.message


def test_state_capped_at_64kb(write):
    src = HEADER + "def on_bar(bar, ctx):\n    ctx.state.setdefault('h', []).append(str(bar))\n    return None\n"
    (p,) = fails(check_file(write(src)), "state")
    assert "grew past 64 KB" in p.message


def test_runtime_guard_blocks_hidden_file_read(write, tmp_path):
    secret = tmp_path / "levels.txt"
    secret.write_text("1")
    src = "import builtins\n" + HEADER + (
        "def on_bar(bar, ctx):\n    try:\n        getattr(builtins, 'op' + 'en')(%r).read()\n"
        "    except Exception:\n        pass\n    return None\n" % str(secret))
    r = check_file(write(src))
    (p,) = fails(r, "io")
    assert p.message.startswith("While running, the file tried to read the file")


def test_guard_hook_blocks_network_and_programs():
    from moonlight_strategies import _runner
    _runner._READ_ROOTS = ("/usr/lib",)
    _runner._ACTIVE = True
    try:
        for event, args in [("socket.connect", (None, ("x", 1))), ("subprocess.Popen", ("ls",)),
                            ("open", ("/tmp/x", "w", 0)), ("open", ("/home/x.csv", "r", 0))]:
            with pytest.raises(PermissionError):
                _runner._hook(event, args)
        _runner._hook("open", ("/usr/lib/python3/x.py", "r", 0))  # library reads allowed
    finally:
        _runner._ACTIVE = False
        _runner._BLOCKED.clear()


def test_runtime_bad_values_fail_with_line(write):
    src = strategy('''
        def on_bar(bar, ctx):
            q = 1.5
            if ctx.position == 0 and not ctx.working:
                return Order("BUY", q, reason="Variable qty, for the test")
            return None
    ''')
    (p,) = fails(check_file(write(src)), "actions")
    assert p.line == 8 and "qty 1.5" in p.message


def test_runtime_bad_return_type_fails(write):
    src = HEADER + "def make():\n    return 'BUY'\n\ndef on_bar(bar, ctx):\n    return make()\n"
    (p,) = fails(check_file(write(src)), "actions")
    assert p.message.startswith("on_bar returned a str.")


def test_runtime_ticks_in_points_fail(write):
    src = HEADER + ("STOP = 2.5\n\ndef on_bar(bar, ctx):\n    if ctx.position == 0 and ctx.can('broker_brackets'):"
                    "\n        return Order('BUY', 1, stop_loss_ticks=STOP, reason='Test entry now')\n")
    (p,) = fails(check_file(write(src)), "ticks")
    assert "looks like points" in p.message and p.line == 8


def test_runtime_cancel_without_tag_fails(write):
    src = HEADER + "TAG = ''\n\ndef on_bar(bar, ctx):\n    return Cancel(TAG)\n"
    assert fails(check_file(write(src)), "cancels")


def test_flat_by_closes_and_refuses_in_run_1_only(write):
    src = strategy('''
        def on_bar(bar, ctx):
            if ctx.position == 0 and not ctx.working:
                return Order("BUY", 1, reason="Hold a long all day, for the test")
            return None
    ''')
    r = check_file(write(src))
    fills1 = [e["text"] for e in events(r, 0, "fill")]
    assert any("Moonlight closed the position at the flat-by time (simulated)" in t for t in fills1)
    assert any("past the flat-by time (15:10)" in e["text"] for e in events(r, 0, "refusal"))
    assert not any("flat-by" in e["text"] for e in events(r, 1))


def test_flat_by_visible_on_ctx(write):
    src = strategy('''
        def on_bar(bar, ctx):
            if ctx.new_session and ctx.session == "rth":
                ctx.log(f"{ctx.session} {ctx.local_time:%H:%M} flat_by={ctx.flat_by and ctx.flat_by.strftime('%H:%M')}")
            return None
    ''')
    r = check_file(write(src))
    assert "ctx.log: rth 08:31 flat_by=15:10" in [e["text"] for e in events(r, 0, "log")]
    assert "ctx.log: rth 08:31 flat_by=None" in [e["text"] for e in events(r, 1, "log")]


def test_brackets_refused_without_broker_brackets(write):
    src = HEADER + ("def on_bar(bar, ctx):\n    if ctx.position == 0 and not ctx.working:\n"
                    "        return Order('BUY', 1, stop_loss_ticks=40, reason='Test entry with a bracket')\n")
    r = check_file(write(src))
    assert any("no broker brackets" in e["text"] for e in events(r, 1, "refusal"))
    assert any("bracket stop" in e["text"] or "bracket target" in e["text"] for e in events(r, 0, "fill"))


def test_restart_difference_warns_about_module_state(write):
    src = strategy('''
        done = {}

        def on_bar(bar, ctx):
            day = ctx.local_time.date().isoformat()
            if ctx.position != 0:
                done[day] = True            # "already traded today", in a module variable
                return Flatten(reason="Close on the next bar")
            if ctx.session == "rth" and day not in done and not ctx.working:
                return Order("BUY", 1, reason="Once a day in regular hours")
            return None
    ''')
    r = check_file(write(src))
    msgs = [p.message for p in r.warnings if p.check == "state"]
    assert any(m.startswith("After the simulated restart at 2025-06-10 16:00 UTC, the file sent different") for m in msgs)
    assert any("module variable done" in m for m in msgs)


@pytest.mark.skipif(importlib.util.find_spec("pandas") is None, reason="pandas not installed")
def test_pandas_strategy_replays(write):
    src = "import pandas as pd\n" + HEADER + (
        "def on_bar(bar, ctx):\n    h = ctx.state.setdefault('c', [])\n    h.append(bar.close)\n    del h[:-20]\n"
        "    m = pd.Series(h).mean()\n    if ctx.position == 0 and not ctx.working and bar.close > m:\n"
        "        return Order('BUY', 1, reason='Close above the pandas average')\n"
        "    if ctx.position > 0 and bar.close < m:\n        return Flatten(reason='Close below the average')\n")
    r = check_file(write(src))
    assert r.status == "passed", [p.message for p in r.problems]


def test_module_dataclass_and_zoneinfo_work(write):
    src = "from dataclasses import dataclass\nfrom zoneinfo import ZoneInfo\n" + HEADER + (
        "@dataclass\nclass Levels:\n    high: float = 0.0\n\nNY = ZoneInfo('America/New_York')\n\n"
        "def on_bar(bar, ctx):\n    t = bar.ts.astimezone(NY)\n    Levels(bar.high)\n    return None\n")
    r = check_file(write(src))
    assert r.status == "passed", [p.message for p in r.problems]


def test_logging_every_bar_does_not_hide_orders(write):
    src = strategy('''
        def on_bar(bar, ctx):
            ctx.log(f"bar {bar.close}")
            if ctx.position == 0 and not ctx.working:
                return Order("BUY", 1, reason="Buy whenever flat, for the test")
            return Flatten(reason="Close on the next bar, for the test")
    ''')
    r = check_file(write(src))
    assert len(events(r, 0, "log")) == 50
    assert len(events(r, 0, "order")) > 100
