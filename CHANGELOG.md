# Changelog

Each release names the Moonlight strategy contract version it targets and the sha256
fingerprint of the canonical prompt it ships. The kit's version follows the contract:
kit 0.2.x targets contract v0.2. A contract change means a new kit release in the same step.

Before a release, `python scripts/check_prompt.py --contract <path to the contract>`
compares the kit's prompt with the contract's prompt; if they differ, the release stops.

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
