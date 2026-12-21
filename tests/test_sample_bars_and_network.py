import ast
import socket

import pytest

from conftest import ROOT, VALID
from moonlight_strategies.sample_bars import SYNTHETIC_LABEL, generate, session_at, tick_size


def test_bars_are_deterministic():
    assert generate("MNQ", "1m") == generate("MNQ", "1m")
    assert generate("MNQ", "1m") != generate("MES", "1m")


def test_bars_cover_several_sessions_and_days():
    bars = generate("MNQ", "1m")
    sessions = {b.session for b in bars}
    days = {b.trading_day for b in bars}
    assert sessions == {"rth", "overnight"} and len(days) >= 3
    switches = sum(1 for a, b in zip(bars, bars[1:]) if a.session != b.session)
    assert switches >= 5
    assert all(b.session != "closed" for b in bars)


@pytest.mark.parametrize("sym,tf", [("MNQ", "1m"), ("MES", "5m"), ("CL", "15m"), ("MNQ", "1h"), ("MNQ", "1d"),
                                    ("MNQ", "30s")])
def test_bars_are_well_formed(sym, tf):
    bars = generate(sym, tf)
    tick = tick_size(sym)
    assert len(bars) >= 40
    for sb in bars:
        b = sb.bar
        assert b.ts.tzinfo is not None and b.ts.utcoffset().total_seconds() == 0
        assert b.low <= min(b.open, b.close) <= max(b.open, b.close) <= b.high
        for v in (b.open, b.high, b.low, b.close):
            assert abs(v / tick - round(v / tick)) < 1e-6
    assert all(a.bar.ts < b.bar.ts for a, b in zip(bars, bars[1:]))


def test_label_says_synthetic():
    assert "Synthetic" in SYNTHETIC_LABEL and "Not market data" in SYNTHETIC_LABEL


def test_session_model():
    from datetime import datetime
    from moonlight_strategies.sample_bars import EXCHANGE_TZ
    at = lambda h, m: datetime(2025, 6, 10, h, m, tzinfo=EXCHANGE_TZ)  # noqa: E731
    assert (session_at(at(8, 29)), session_at(at(8, 30)), session_at(at(14, 59)), session_at(at(15, 0)),
            session_at(at(16, 0)), session_at(at(17, 0))) == ("overnight", "rth", "rth", "overnight", "closed",
                                                             "overnight")


NETWORK_MODULES = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "ftplib", "smtplib",
                   "websocket", "websockets"}


def test_package_never_imports_network_modules():
    for path in (ROOT / "src/moonlight_strategies").rglob("*.py"):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [(node.module or "").split(".")[0]]
            else:
                continue
            assert not set(mods) & NETWORK_MODULES, (path.name, mods)


def test_check_makes_no_network_calls(write, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network call attempted")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    from moonlight_strategies.checker import check_file
    assert check_file(write(VALID)).status == "passed"
