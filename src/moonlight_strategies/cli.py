"""Command line: moonlight-strategies check | replay | prompt | bars | examples.

Everything runs on this computer. No network calls.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from ._examples import copy_examples, example_files
from .checker import DEFAULT_TIMEOUT, EXIT_NOT_CHECKED, check_file, format_replay, format_report
from .prompt import CONTRACT_VERSION, fingerprint, load_prompt
from .sample_bars import generate, to_csv


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="moonlight-strategies",
        description=f"Moonlight starter kit {__version__} (contract {CONTRACT_VERSION}). Check a strategy file "
                    "locally, replay it over synthetic sample bars, or print the prompt for your AI.")
    p.add_argument("--version", action="version", version=f"moonlight-strategies {__version__} "
                   f"(contract {CONTRACT_VERSION})")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("check", help="check a strategy file against the Moonlight contract")
    c.add_argument("file", nargs="+", help="the strategy .py file (one file per strategy)")
    c.add_argument("--json", action="store_true", help="print the result as JSON")
    c.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds allowed for the replay")
    c.add_argument("--no-replay", action="store_true", help="static checks only")

    r = sub.add_parser("replay", help="replay a strategy over synthetic sample bars and list every event")
    r.add_argument("file")
    r.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)

    pr = sub.add_parser("prompt", help="print the canonical prompt to paste into your AI")
    pr.add_argument("--fingerprint", action="store_true", help="print the prompt's sha256 fingerprint instead")

    b = sub.add_parser("bars", help="print the synthetic sample bars as CSV")
    b.add_argument("--symbol", default="MNQ")
    b.add_argument("--timeframe", default="1m")

    e = sub.add_parser("examples", help="list the example strategy files, or copy them to a folder")
    e.add_argument("--out", metavar="DIR", help="copy the example files into DIR")
    e.add_argument("--force", action="store_true", help="with --out, overwrite files that already exist")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "prompt":
        text = load_prompt()
        sys.stdout.write((fingerprint(text) + "\n") if args.fingerprint else text)
        return 0
    if args.command == "bars":
        sys.stdout.write(to_csv(generate(args.symbol, args.timeframe)))
        return 0
    if args.command == "examples":
        if not args.out:
            sys.stdout.write("".join(f"{path}\n" for path in example_files()))
            return 0
        written, existing = copy_examples(args.out, force=args.force)
        if existing:
            sys.stdout.write("Nothing copied. These files already exist (use --force to overwrite them):\n"
                             + "".join(f"  {path}\n" for path in existing))
            return EXIT_NOT_CHECKED
        sys.stdout.write("".join(f"{path}\n" for path in written))
        return 0
    if args.command == "replay":
        report = check_file(args.file, timeout=args.timeout)
        if report.replay is None:
            sys.stdout.write(format_report(report))
            return report.exit_code
        lines = [f"Replay of {args.file}"] + format_replay(report, verbose=True)
        printed = (report.replay.get("printed") or "").strip()
        if printed:
            lines += ["", "The file printed (first lines; use ctx.log for the trader's log):"]
            lines += ["  " + line for line in printed.splitlines()[:10]]
        if report.failures:
            lines += ["", f"The file has {len(report.failures)} problem(s); run: moonlight-strategies check "
                      f"{args.file}"]
        sys.stdout.write("\n".join(lines) + "\n")
        return report.exit_code
    # check
    if len(args.file) > 1:
        sys.stdout.write("A Moonlight strategy is one Python file. Check one file at a time, for example:\n"
                         f"  moonlight-strategies check {args.file[0]}\n")
        return EXIT_NOT_CHECKED
    report = check_file(args.file[0], timeout=args.timeout, replay=not args.no_replay)
    if args.json:
        sys.stdout.write(json.dumps(report.to_dict(), indent=2, default=str) + "\n")
    else:
        sys.stdout.write(format_report(report))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
