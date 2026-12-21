"""The example strategies ship inside the package, as the same bytes as the repo's examples/ folder."""

import importlib.util
import shutil
import subprocess
import sys
import zipfile

import pytest

from conftest import EXAMPLES, ROOT
from moonlight_strategies import examples_dir
from moonlight_strategies._examples import copy_examples, example_files

FIVE = {"first_demo_trade.py", "brackets_or_own_stop.py", "state_across_restarts.py", "session_flat_by.py",
        "copy_for_second_slot.py"}


def test_examples_dir_has_the_five_examples_identical_to_the_repo():
    found = {p.name: p for p in examples_dir().glob("*.py")}
    assert set(found) == FIVE
    for repo_file in EXAMPLES:
        assert found[repo_file.name].read_bytes() == repo_file.read_bytes(), repo_file.name


def test_examples_command_lists_the_files(cli):
    r = cli("examples")
    assert r.returncode == 0, r.stderr
    listed = [line for line in r.stdout.splitlines() if line.strip()]
    assert {line.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for line in listed} == FIVE
    assert listed == [str(p) for p in example_files()]


def test_examples_out_copies_and_never_overwrites_without_force(cli, tmp_path):
    out = tmp_path / "mine"
    r = cli("examples", "--out", out)
    assert r.returncode == 0, r.stderr
    assert {p.name for p in out.iterdir()} == FIVE
    for repo_file in EXAMPLES:
        assert (out / repo_file.name).read_bytes() == repo_file.read_bytes()

    edited = out / "first_demo_trade.py"
    edited.write_text("# my own edits\n", encoding="utf-8")
    r = cli("examples", "--out", out)
    assert r.returncode == 2
    assert "already exist" in r.stdout
    assert edited.read_text(encoding="utf-8") == "# my own edits\n"

    r = cli("examples", "--out", out, "--force")
    assert r.returncode == 0, r.stderr
    assert edited.read_bytes() == (ROOT / "examples" / "first_demo_trade.py").read_bytes()


def test_copy_writes_nothing_when_any_target_exists(tmp_path):
    (tmp_path / "session_flat_by.py").write_text("x = 1\n", encoding="utf-8")
    written, existing = copy_examples(tmp_path)
    assert written == [] and [p.name for p in existing] == ["session_flat_by.py"]
    assert [p.name for p in tmp_path.iterdir()] == ["session_flat_by.py"]


def _build_wheel(out_dir):
    """Build the wheel offline with hatchling (if importable) or uv. None if no build tool is available."""
    if importlib.util.find_spec("hatchling") is not None:
        cmd = [sys.executable, "-c", "import sys; from hatchling.build import build_wheel; build_wheel(sys.argv[1])",
               str(out_dir)]
    elif shutil.which("uv"):
        cmd = ["uv", "build", "--wheel", "--offline", "--out-dir", str(out_dir), str(ROOT)]
    else:
        return None
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        pytest.skip(f"could not build the wheel offline (build backend not available?):\n{r.stdout}\n{r.stderr}")
    wheels = list(out_dir.glob("*.whl"))
    assert len(wheels) == 1, wheels
    return wheels[0]


def test_built_wheel_contains_the_examples(tmp_path):
    wheel = _build_wheel(tmp_path / "dist")
    if wheel is None:
        pytest.skip("no wheel build tool available (hatchling or uv)")
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        packaged = {n.rsplit("/", 1)[1] for n in names if n.startswith("moonlight_strategies/examples/")
                    and n.endswith(".py")}
        assert packaged == FIVE
        for repo_file in EXAMPLES:
            assert zf.read(f"moonlight_strategies/examples/{repo_file.name}") == repo_file.read_bytes()
        # Not duplicated anywhere else in the wheel.
        assert sum(n.endswith("/first_demo_trade.py") for n in names) == 1
        site = tmp_path / "site"
        zf.extractall(site)

    # Import from the unpacked wheel, as an installed package would, and find the examples.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import moonlight_strategies as m; "
            "print(m.__file__); print(m.examples_dir())")
    r = subprocess.run([sys.executable, "-c", code, str(site)], capture_output=True, text=True, timeout=60,
                       cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    module_file, ex_dir = r.stdout.splitlines()
    assert module_file.startswith(str(site))
    assert ex_dir == str(site / "moonlight_strategies" / "examples")
