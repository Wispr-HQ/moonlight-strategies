from datetime import datetime, timezone

import moonlight_strategies as ms
from moonlight_strategies.interface import CTX_FIELDS, Context


def test_public_names_import():
    from moonlight_strategies import Bar, Cancel, Flatten, Order, Working  # noqa: F401
    assert ms.__version__ == "0.2.0"


def test_order_defaults_match_contract():
    o = ms.Order("BUY", 1)
    assert (o.type, o.price, o.stop_loss_ticks, o.take_profit_ticks, o.tag, o.reason) == \
        ("market", None, None, None, "", "")
    o = ms.Order("SELL", 2, "limit", 100.25, 8, 16, "t", "why")
    assert (o.side, o.qty, o.type, o.price, o.stop_loss_ticks, o.take_profit_ticks, o.tag, o.reason) == \
        ("SELL", 2, "limit", 100.25, 8, 16, "t", "why")
    assert ms.Flatten().reason == "" and ms.Cancel("x").tag == "x"


def test_order_equality_ignores_origin():
    assert ms.Order("BUY", 1, reason="r") == ms.Order("BUY", 1, reason="r")


def test_bar_fields():
    b = ms.Bar("MNQ", datetime(2025, 1, 1, tzinfo=timezone.utc), 1.0, 2.0, 0.5, 1.5, 10)
    assert (b.symbol, b.open, b.high, b.low, b.close, b.volume) == ("MNQ", 1.0, 2.0, 0.5, 1.5, 10)


def test_ctx_protocol_lists_every_contract_field():
    assert set(CTX_FIELDS) == {"position", "avg_price", "balance", "symbol", "working", "state", "session",
                               "new_session", "local_time", "flat_by", "can", "log"}
    for name in CTX_FIELDS:
        assert name in Context.__doc__


def test_replay_ctx_satisfies_protocol():
    from moonlight_strategies.replay import DEFAULT_RUNS, ReplayContext, Simulator
    from moonlight_strategies.sample_bars import generate
    sim = Simulator(DEFAULT_RUNS[0], generate(), lambda: None, "x.py", [], lambda f: f())
    assert isinstance(ReplayContext(sim, {}), Context)
