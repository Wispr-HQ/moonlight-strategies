"""The canonical Moonlight prompt: load it, fingerprint it, compare it with the contract.

The prompt file in this package is a copy of the quoted block under
"## ⭑ THE PROMPT" in the Moonlight strategy contract. It is never edited on its own.

Plain-text choice: the copy keeps every word, line break, backtick and code indent of
the contract's prompt, and drops the Markdown emphasis markers (``**bold**`` and
``*italic*``), because a trader pastes plain text into their AI. The same rules are
applied when the prompt is extracted from the contract, so the two can be compared
exactly.

Fingerprint: sha256 of the prompt text encoded as UTF-8, with LF line endings and
exactly one trailing newline.
"""

from __future__ import annotations

import hashlib
import re
from importlib import resources
from pathlib import Path

CONTRACT_VERSION = "v0.2"
PROMPT_RESOURCE = "prompt_contract_v0.2.txt"
PROMPT_HEADING = "## ⭑ THE PROMPT"

_BOLD = re.compile(r"\*\*")
# *italic* : a single star that opens before a non-space and closes after a non-space.
_ITALIC = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")


def normalize(text: str) -> str:
    """LF line endings, no trailing spaces on lines, exactly one trailing newline."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return "\n".join(lines).strip("\n") + "\n"


def strip_emphasis(text: str) -> str:
    """Drop Markdown bold and italic markers, keep the words."""
    text = _BOLD.sub("", text)
    return _ITALIC.sub(r"\1", text)


def load_prompt() -> str:
    """The canonical prompt text shipped with this package (contract v0.2)."""
    raw = resources.files("moonlight_strategies").joinpath(PROMPT_RESOURCE).read_text("utf-8")
    return normalize(raw)


def fingerprint(text: str) -> str:
    """sha256 hex digest of the normalized prompt text."""
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def extract_from_contract(contract_text: str) -> str:
    """Pull the canonical prompt out of the contract Markdown.

    Takes the first run of ``>`` quote lines after the "## ⭑ THE PROMPT" heading,
    removes the quote markers, and applies the plain-text rules above.
    """
    lines = contract_text.replace("\r\n", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith(PROMPT_HEADING)), None)
    if start is None:
        raise ValueError(f'No "{PROMPT_HEADING}" heading found in the contract file.')
    block: list[str] = []
    for line in lines[start + 1:]:
        if line.startswith(">"):
            block.append(line[2:] if line.startswith("> ") else line[1:])
        elif block:
            break
    if not block:
        raise ValueError("No quoted prompt block found under the prompt heading.")
    return normalize(strip_emphasis("\n".join(block)))


def compare_with_contract(contract_path: str | Path) -> tuple[bool, str, str]:
    """Return (match, kit_fingerprint, contract_fingerprint)."""
    contract_prompt = extract_from_contract(Path(contract_path).read_text("utf-8"))
    kit_prompt = load_prompt()
    kit_fp, contract_fp = fingerprint(kit_prompt), fingerprint(contract_prompt)
    return kit_fp == contract_fp, kit_fp, contract_fp
