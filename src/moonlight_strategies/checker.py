"""Check a strategy file against the Moonlight contract v0.2, locally.

Static checks read the file; the replay runs it over synthetic sample bars in a separate
Python process with a timeout. The checker checks the file format only. Rules that depend
on a particular slot, account, broker or prop firm are checked by Moonlight when the file
is applied to a slot, not here.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import messages as M
from .messages import Problem
from .prompt import CONTRACT_VERSION, load_prompt
from .replay import DEFAULT_RUNS
from .sample_bars import DEFAULT_TICK, SYNTHETIC_LABEL, generate, known_symbol, parse_timeframe
from .static_checks import check_source

DEFAULT_TIMEOUT = 60.0
EXIT_PASS, EXIT_FAIL, EXIT_NOT_CHECKED = 0, 1, 2


@dataclass
class Report:
    path: str
    status: str = "failed"  # "passed", "failed", "not_checked"
    problems: list[Problem] = field(default_factory=list)  # failures and warnings
    name: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    older_format: bool = False
    replay: dict | None = None
    replay_note: str = ""
    not_checked_reason: str = ""
    # False when the file couldn't be read or parsed, so only the file check ran.
    static_checks_run: bool = field(default=False, repr=False)

    @property
    def failures(self) -> list[Problem]:
        return [p for p in self.problems if not p.warning]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.problems if p.warning]

    @property
    def exit_code(self) -> int:
        return {"passed": EXIT_PASS, "failed": EXIT_FAIL}.get(self.status, EXIT_NOT_CHECKED)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("static_checks_run", None)
        d["problems"] = [p.to_dict() for p in self.problems]
        d["exit_code"] = self.exit_code
        d["contract_version"] = CONTRACT_VERSION
        return d


def check_file(path: str | os.PathLike, timeout: float = DEFAULT_TIMEOUT, replay: bool = True) -> Report:
    p = Path(path)
    report = Report(path=str(p))
    if p.is_dir():
        report.status = "not_checked"
        report.not_checked_reason = (f"{p} is a folder. A Moonlight strategy is one Python file; check one file at a "
                                     "time.")
        return report
    if not p.is_file():
        report.status = "not_checked"
        report.not_checked_reason = f"No file at {p}."
        return report
    if p.suffix != ".py":
        report.problems.append(Problem("file", f"The file is named {p.name}. A Moonlight strategy is one Python "
                                       "file ending in .py.",
                                       "Give me my Moonlight strategy as one Python file ending in .py."))
    try:
        src = p.read_text("utf-8")
    except UnicodeDecodeError:
        report.problems.append(Problem("file", "The file isn't plain UTF-8 text, so it can't be read as Python.",
                                       "Give me my Moonlight strategy again as plain Python text (UTF-8)."))
        report.status = "failed"
        return report
    st = check_source(src, str(p.resolve()))
    report.problems.extend(st.problems)
    report.name, report.symbol, report.timeframe = st.name, st.symbol, st.timeframe
    report.older_format = st.older_format
    report.static_checks_run = st.parsed
    if not replay:
        report.replay_note = "Replay skipped (--no-replay)."
    elif not st.can_replay:
        report.replay_note = "Replay not run: fix the problems above first, then check again."
    else:
        _run_replay(report, p.resolve(), st, timeout)
    if report.status != "not_checked":
        report.status = "failed" if report.failures else "passed"
    return report


def _child_command() -> list[str]:
    pkg_parent = str(Path(__file__).resolve().parent.parent)
    code = ("import sys; sys.path.insert(0, %r); from moonlight_strategies._runner import main; "
            "raise SystemExit(main())" % pkg_parent)
    return [sys.executable, "-I", "-B", "-c", code]


def run_replay_raw(path: Path, symbol: str, timeframe: str, preload: list[str], timeout: float,
                   runs: list[dict]) -> tuple[str, dict | None, str]:
    """Run the replay child. Returns (outcome, result, stderr); outcome is ok|timeout|died."""
    from ._runner import RESULT_MARKER

    cfg = {"path": str(path), "symbol": symbol, "timeframe": timeframe, "preload": preload, "timeout": timeout,
           "runs": runs}
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})
    try:
        proc = subprocess.run(_child_command(), input=json.dumps(cfg), capture_output=True, text=True,
                              timeout=timeout, env=env, cwd=str(path.parent))
    except subprocess.TimeoutExpired:
        return "timeout", None, ""
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_MARKER):
            return "ok", json.loads(line[len(RESULT_MARKER):]), proc.stderr
    return "died", None, (proc.stderr or "")[-2000:]


def _run_replay(report: Report, path: Path, st, timeout: float) -> None:
    symbol = st.symbol or "MNQ"
    timeframe = st.timeframe if st.timeframe and parse_timeframe(st.timeframe) else "1m"
    runs = [asdict(r) for r in DEFAULT_RUNS]
    hidden = dict(runs[0], label="_compare: run 1 without the restart", restart=False)
    preload = [m for m, used in (("numpy", st.uses_numpy), ("pandas", st.uses_pandas)) if used]
    outcome, result, stderr = run_replay_raw(path, symbol, timeframe, preload, timeout, runs + [hidden])
    if outcome == "timeout":
        report.problems.append(Problem(
            "replay", f"The file didn't finish the replay within {timeout:g} seconds. on_bar may loop forever or "
            "do too much work per bar.",
            "My Moonlight strategy doesn't finish quickly: on_bar must return promptly on every bar. Remove any "
            "endless loop or waiting, and avoid recomputing over the whole history on every bar."))
        return
    if outcome == "died" or result is None:
        last = stderr.strip().splitlines()[-1] if stderr.strip() else "no error message"
        report.problems.append(Problem(
            "replay", f"The replay process stopped before finishing ({last}). The file may use too much memory or "
            "end the program.",
            f"My Moonlight strategy stops the Python process when it runs ({last}). Fix it so it runs bar after bar "
            "without using huge amounts of memory or exiting."))
        return
    if result.get("missing"):
        mod = result["missing"]
        report.status = "not_checked"
        report.not_checked_reason = (f"The file uses {mod}, which isn't installed on this computer, so the replay "
                                     f"couldn't run. Install it with: pip install \"moonlight-strategies[replay]\" "
                                     f"(Moonlight itself includes {mod}).")
        return
    for d in result["problems"]:
        prob = Problem.from_dict(d)
        if not any(q.check == prob.check and q.message == prob.message for q in report.problems):
            report.problems.append(prob)
    visible = [r for r in result["runs"] if not r["hidden"]]
    compare = next((r for r in result["runs"] if r["hidden"]), None)
    report.replay = {"runs": visible, "symbol": symbol, "timeframe": timeframe, "printed": result.get("printed", "")}
    notes = []
    if not known_symbol(symbol):
        notes.append(f"The checker doesn't know the tick size of {symbol}; the replay used {DEFAULT_TICK}.")
    if st.timeframe and not parse_timeframe(st.timeframe):
        notes.append("The replay used 1-minute bars.")
    report.replay_note = " ".join(notes)
    _restart_diff(report, visible[0] if visible else None, compare)


def _restart_diff(report: Report, with_restart: dict | None, without: dict | None) -> None:
    if not with_restart or not without or with_restart["crashed"] or without["crashed"]:
        return
    ri = with_restart["restart_index"]
    if ri is None:
        return
    a = [(i, tuple(s)) for i, s in with_restart["signatures"] if i >= ri]
    b = [(i, tuple(s)) for i, s in without["signatures"] if i >= ri]
    if a == b:
        return
    first = next((x for x, y in zip(a, b) if x != y), None) or (a[len(b)] if len(a) > len(b) else b[len(a)])
    bars = generate(report.replay["symbol"], report.replay["timeframe"]) if report.replay else []
    idx, sig = first
    when = bars[idx].bar.ts.strftime("%Y-%m-%d %H:%M UTC") if idx < len(bars) else "?"
    what = " ".join(str(x) for x in sig[:4] if x is not None) if sig[0] == "Order" else " ".join(map(str, sig))
    report.problems.append(Problem(
        "state", f"After the simulated restart at {with_restart['restart_at']}, the file sent different actions than "
        f"in the same replay without a restart (first difference: {what} at {when}). Module variables reset on "
        "restart; anything that must survive one "
        "belongs in ctx.state. (If the difference comes from randomness, the computer's clock, or an indicator "
        "that needs more than 60 warm-up bars, this can be fine.)",
        "My Moonlight strategy behaves differently after a restart. Moonlight reloads the file on restart, so "
        "module-level variables reset; only ctx.state survives (as JSON). Move anything like \"already traded "
        "today\", the current trade's stop, or which leg of a scale-in I'm in into ctx.state, and make sure the "
        "strategy makes the same decisions after a restart.", warning=True))


# -- formatting ------------------------------------------------------------------------------

def _wrap(text: str, indent: str = "  ", subsequent: str | None = None) -> str:
    import textwrap
    return textwrap.fill(text, width=100, initial_indent=indent, subsequent_indent=indent if subsequent is None
                         else subsequent,
                         break_long_words=False, break_on_hyphens=False)


def older_format_prompt() -> str:
    return ("This strategy was written for an older Moonlight format. Rewrite it for the current Moonlight format "
            "described below, keeping the same trading idea and changing only what the format needs. Give me the "
            "whole file.\n\n" + load_prompt() + "\nHere is the strategy to update:\n<paste the strategy file here>\n")


def check_marks(report: Report) -> dict[str, str]:
    """Each check's result: "ok", "problem" or "not run".

    The replay is "not run" when no replay result exists. When the file couldn't be read or
    parsed, only the file check ran; every other check is "not run".
    """
    failed_checks = {p.check for p in report.failures}
    marks = {}
    for cid, _ in M.CHECKS:
        if cid == "replay" and report.replay is None:
            marks[cid] = "not run"
        elif cid != "file" and not report.static_checks_run:
            marks[cid] = "not run"
        else:
            marks[cid] = "problem" if cid in failed_checks else "ok"
    return marks


def format_report(report: Report, verbose_replay: bool = False) -> str:
    out: list[str] = []
    if report.status == "not_checked":
        out += [M.NOT_CHECKED, "", _wrap(report.not_checked_reason, "")]
        return "\n".join(out) + "\n"
    if report.status == "passed":
        out.append(M.PASSED)
    else:
        if report.older_format:
            out += [M.OLDER_FORMAT, ""]
        out.append(M.FAILED)
    out.append("")
    desc = ", ".join(f"{k} \"{v}\"" for k, v in (("NAME", report.name), ("SYMBOL", report.symbol),
                                                 ("TIMEFRAME", report.timeframe)) if v)
    out.append(f"File: {report.path}" + (f" ({desc})" if desc else ""))
    if not report.static_checks_run:
        # Not UTF-8 text or a syntax error: nothing was read, so no target can be judged.
        out.append("Not judged: the file couldn't be read.")
    elif report.status == "passed":
        out.append(f"Targets: Moonlight contract {CONTRACT_VERSION}, judged by what the file uses.")
    elif report.older_format:
        out.append("Targets: an older Moonlight format, judged by what the file uses.")
    else:
        out.append(f"Targets: Moonlight contract {CONTRACT_VERSION}, judged by what the file uses, with the "
                   "problems below.")
    out.append("")
    if report.failures:
        n = len(report.failures)
        out.append(f"{n} problem{'s' if n != 1 else ''} to fix:")
        for i, p in enumerate(report.failures, 1):
            out.append("")
            out.append(_wrap(f"Problem {i}: {p.message}", ""))
            out.append(_wrap(f"Why: {p.why}"))
            out.append(f"  {M.PASTE_LABEL}")
            out.append(_wrap(p.paste, "    "))
        if report.older_format:
            out += ["", "Prompt for your AI (copy everything between the lines):", "-" * 60,
                    older_format_prompt().rstrip("\n"), "-" * 60]
        out.append("")
    marks = check_marks(report)
    out.append("Checked:")
    for cid, text in M.CHECKS:
        out.append(_wrap(f"[{marks[cid]}] {text}", "  ", "       "))
    out.append("")
    if report.warnings:
        out.append(f"Warnings ({len(report.warnings)}), the file can still run:")
        for w in report.warnings:
            out.append(_wrap(f"- {w.message}", "  ", "    "))
            out.append(f"    {M.PASTE_LABEL}")
            out.append(_wrap(w.paste, "      "))
    else:
        out.append("Warnings: none.")
    out.append("")
    out += format_replay(report, verbose_replay)
    if report.status == "failed":
        out += ["", _wrap("Copy this whole report to your AI to fix the file, then check it again.", "")]
    return "\n".join(out).rstrip("\n") + "\n"


def format_replay(report: Report, verbose: bool = False, limit: int = 12) -> list[str]:
    out: list[str] = []
    if report.replay is None:
        out.append("Replay: " + (report.replay_note or "not run."))
        return out
    r = report.replay
    out.append(f"Replay over {SYNTHETIC_LABEL[0].lower()}{SYNTHETIC_LABEL[1:]}")
    out.append(M.REPLAY_LABEL)
    if report.replay_note:
        out.append(_wrap(report.replay_note, ""))
    for run in r["runs"]:
        c = run["counts"]
        out.append(f"  {run['label']}:")
        out.append(f"    {c['bars']} bars delivered ({c['warmup_bars']} warm-up), restart at "
                   f"{run['restart_at'] or '-'}; orders sent {c['orders_sent']}, simulated fills {c['fills']}, "
                   f"refused {c['refusals']}, cancels {c['cancels']}, flattens {c['flattens']}, log lines {c['logs']}"
                   + (", stopped by a crash" if run["crashed"] else ""))
        if c.get("returned_in_warmup"):
            out.append(f"    {c['returned_in_warmup']} action(s) returned on warm-up bars were checked but not sent.")
        events = [e for e in run["events"] if verbose or e["kind"] != "log"]
        shown = events if verbose else events[:limit]
        for e in shown:
            out.append(f"    {e['ts']} ({e['local']} exchange time)  {e['text']}")
        if len(events) > len(shown):
            out.append(f"    ... {len(events) - len(shown)} more (see: moonlight-strategies replay {report.path})")
    return out
