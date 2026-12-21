#!/usr/bin/env python3
"""Release check: the kit's prompt must be the contract's canonical prompt, word for word.

    python scripts/check_prompt.py                      # fingerprint + CHANGELOG check
    python scripts/check_prompt.py --contract PATH      # also compare with the contract file

Prints the sha256 fingerprint of the kit's prompt, checks that CHANGELOG.md records it,
and, given the contract file, extracts the prompt from the contract (the quoted block
under "## ⭑ THE PROMPT", quote markers and Markdown emphasis removed) and compares.
Exit code 0 when everything matches, 1 when anything differs: the release stops.
Runs locally; no network.
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from moonlight_strategies.prompt import (  # noqa: E402
    CONTRACT_VERSION, extract_from_contract, fingerprint, load_prompt,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--contract", help="path to biz_moonlight_contract.md to compare against")
    ap.add_argument("--changelog", default=str(ROOT / "CHANGELOG.md"))
    args = ap.parse_args(argv)

    kit = load_prompt()
    fp = fingerprint(kit)
    ok = True
    print(f"Kit prompt (contract {CONTRACT_VERSION}) sha256: {fp}")

    changelog = Path(args.changelog)
    if changelog.is_file() and fp in changelog.read_text("utf-8"):
        print(f"CHANGELOG records this fingerprint: yes ({changelog.name})")
    else:
        print(f"CHANGELOG records this fingerprint: NO. Add it to {changelog} before releasing.")
        ok = False

    if args.contract:
        contract = extract_from_contract(Path(args.contract).read_text("utf-8"))
        cfp = fingerprint(contract)
        print(f"Contract prompt sha256:              {cfp}")
        if cfp == fp:
            print("The kit's prompt matches the contract's prompt word for word.")
        else:
            ok = False
            print("DIFFERENT: the kit's prompt does not match the contract's prompt. The release stops.")
            sys.stdout.writelines(difflib.unified_diff(
                contract.splitlines(keepends=True), kit.splitlines(keepends=True),
                fromfile="contract", tofile="kit"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
