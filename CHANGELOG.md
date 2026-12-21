# Changelog

Each release names the Moonlight strategy contract version it targets and the sha256
fingerprint of the canonical prompt it ships. The kit's version follows the contract:
kit 0.2.x targets contract v0.2. A contract change means a new kit release in the same step.

Before a release, `python scripts/check_prompt.py --contract <path to the contract>`
compares the kit's prompt with the contract's prompt; if they differ, the release stops.

## 0.2.2 (unreleased, local only)

- Targets: **Moonlight strategy contract v0.2** (unchanged).
- Prompt: unchanged. Prompt sha256 fingerprint:
  `3ebd8fd924dea76208ff10b1228db77d18664a3530f621e6bbc30a7c4edec5e2`
- Checker: when a file can't be read as UTF-8 text or has a Python syntax error, the report
  no longer prints a "Targets: ..." line claiming the file was judged by what it uses. It
  prints `Not judged: the file couldn't be read.` instead. Every other Targets line is
  unchanged. A missing file or a folder is still reported as not checked, with no Targets line.
- Release workflow (`.github/workflows/release.yml`): on a `v*` tag or a manual run, tests on
  Python 3.11, 3.12 and 3.13, builds the sdist and wheel once (3.12), checks that the tag is
  exactly `v` + the pyproject version (tag runs only) and that the built file names carry that
  version, then publishes to PyPI with trusted publishing (OIDC, `pypi` environment). No
  tokens or secrets.
- CI workflow (`.github/workflows/ci.yml`): on pushes to `master`, pull requests and manual
  runs, tests on Python 3.11, 3.12 and 3.13; on 3.12 it also builds and checks that the wheel
  contains `moonlight_strategies/examples/`.

## 0.2.1 (unreleased, local only)

- Targets: **Moonlight strategy contract v0.2** (unchanged).
- Prompt: unchanged. Prompt sha256 fingerprint:
  `3ebd8fd924dea76208ff10b1228db77d18664a3530f621e6bbc30a7c4edec5e2`
- The wheel now includes the five example strategies as package data under
  `moonlight_strategies/examples/`, built from the repo's `examples/` folder (one source copy).
  New: `moonlight_strategies.examples_dir()` and `moonlight-strategies examples` (lists the
  example file paths; `--out DIR` copies them into a folder and never overwrites existing files
  unless `--force` is given).
- Warm-up bars, now confirmed by Moonlight: Moonlight runs a strategy on warm-up bars, but none
  of the orders (or other actions) it returns on warm-up bars are sent. The replay already
  behaved this way; a test now covers `Order`, `Cancel` and `Flatten` returned on warm-up bars.
  `docs/contract.md` and the README say so, and the contract page no longer lists it as an
  unconfirmed choice of this kit.
- License holder: Moonlight Software LLC (LICENSE and the package authors).
- Checker: when a file can't be read as UTF-8 text or has a Python syntax error, only the
  file check runs. The "Checked:" list now marks every later check `[not run]` instead of
  `[ok]`. Checks that ran keep their real result; a passing file's report is unchanged. The
  `--json` output has no per-check list and is unchanged.
- `examples/brackets_or_own_stop.py`: the closing comment now matches the code. Without
  broker brackets the strategy looks at each closed bar's low and high, so a stop touched
  inside the bar is seen, but not until the bar closes. The exit is a market order, so gaps
  and fast moves can fill well past the stop. No logic changed. The packaged copy is built
  from this same file.
- Wording: Moonlight hasn't launched, so README.md, llms.txt and docs/contract.md now say
  what Moonlight "is built to" do instead of describing it as a running product. The README
  no longer says "with a couple of clicks". The canonical prompt and the checker's messages
  are unchanged.

## 0.2.0 (unreleased, local only)

- Targets: **Moonlight strategy contract v0.2**.
- Prompt: `src/moonlight_strategies/prompt_contract_v0.2.txt`, copied word for word from the
  contract's canonical prompt (revised 2026-12-21), as plain text without Markdown emphasis.
- Prompt sha256 fingerprint: `3ebd8fd924dea76208ff10b1228db77d18664a3530f621e6bbc30a7c4edec5e2`
- Interface: `Bar`, `Order`, `Flatten`, `Cancel`, `Working`, and the `ctx` description (`Context`).
- Checker: `moonlight-strategies check FILE` (also `python -m moonlight_strategies check FILE`),
  `replay`, `prompt`, `bars`.
- Examples: first demo trade, brackets or own stop, state across restarts, session and flat-by,
  a copy for a second slot.
- Synthetic sample bars, generated deterministically. Not market data.
