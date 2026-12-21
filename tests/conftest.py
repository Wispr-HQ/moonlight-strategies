import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = sorted((ROOT / "examples").glob("*.py"))
CONTRACT = Path("/workspace/moonlight-record/moonlight-record/biz_moonlight_contract.md")

HEADER = 'NAME = "Test strategy"\nSYMBOL = "MNQ"\nTIMEFRAME = "1m"\n'

# A small valid strategy. Tests swap pieces of it to make failing cases.
VALID = HEADER + textwrap.dedent('''
    def on_bar(bar, ctx):
        if ctx.position == 0 and not ctx.working:
            if ctx.can("broker_brackets"):
                return Order("BUY", 1, stop_loss_ticks=40, take_profit_ticks=40, tag="t",
                             reason="Test entry with a bracket")
            return Order("BUY", 1, tag="t", reason="Test entry without a bracket")
        if ctx.position != 0 and not ctx.can("broker_brackets"):
            return Flatten(reason="Test exit on the next bar")
        return None
''')


@pytest.fixture
def write(tmp_path):
    """write(source, name='strategy.py') -> Path of a strategy file in a temp folder."""
    def _write(src: str, name: str = "strategy.py") -> Path:
        p = tmp_path / name
        p.write_text(textwrap.dedent(src) if src.startswith("\n") else src, encoding="utf-8")
        return p
    return _write


def strategy(body: str, header: str = HEADER) -> str:
    """Header + a dedented body."""
    return header + textwrap.dedent(body)


@pytest.fixture
def cli():
    """Run the real command line in a subprocess: cli(*args) -> CompletedProcess."""
    import subprocess

    def _run(*args, timeout=120):
        return subprocess.run([sys.executable, "-m", "moonlight_strategies", *map(str, args)],
                              capture_output=True, text=True, timeout=timeout, cwd=str(ROOT))
    return _run
