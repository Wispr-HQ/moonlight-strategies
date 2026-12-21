import hashlib

import pytest

from conftest import CONTRACT, ROOT
from moonlight_strategies import CONTRACT_VERSION, load_prompt
from moonlight_strategies.prompt import (
    compare_with_contract, extract_from_contract, fingerprint, normalize, strip_emphasis,
)

EXPECTED_FP = "3ebd8fd924dea76208ff10b1228db77d18664a3530f621e6bbc30a7c4edec5e2"


def test_prompt_is_marked_with_contract_version():
    assert CONTRACT_VERSION == "v0.2"
    assert (ROOT / "src/moonlight_strategies/prompt_contract_v0.2.txt").is_file()


def test_prompt_starts_and_ends_like_the_contract():
    p = load_prompt()
    assert p.startswith("Write me a trading strategy that runs on Moonlight.\n")
    assert p.rstrip().endswith("what market conditions it will lose money in.")
    assert "**" not in p  # plain text: Markdown bold removed
    assert "    NAME = \"...\"       # short label shown in the app" in p  # code indent kept


def test_fingerprint_is_sha256_of_normalized_text():
    p = load_prompt()
    assert fingerprint(p) == hashlib.sha256(p.encode("utf-8")).hexdigest() == EXPECTED_FP
    assert fingerprint(p.replace("\n", "\r\n") + "\n\n") == EXPECTED_FP


def test_changelog_records_fingerprint_and_contract_version():
    text = (ROOT / "CHANGELOG.md").read_text("utf-8")
    assert EXPECTED_FP in text
    assert "contract v0.2" in text


@pytest.mark.skipif(not CONTRACT.is_file(), reason="contract file not available on this computer")
def test_prompt_matches_contract_word_for_word():
    match, kit_fp, contract_fp = compare_with_contract(CONTRACT)
    assert match, (kit_fp, contract_fp)


@pytest.mark.skipif(not CONTRACT.is_file(), reason="contract file not available on this computer")
def test_check_prompt_script_passes_against_contract():
    import subprocess
    import sys
    r = subprocess.run([sys.executable, str(ROOT / "scripts/check_prompt.py"), "--contract", str(CONTRACT)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "matches the contract's prompt word for word" in r.stdout


def test_check_prompt_script_fails_when_contract_differs(tmp_path):
    import subprocess
    import sys
    fake = tmp_path / "contract.md"
    body = "\n".join("> " + line if line else ">" for line in load_prompt().splitlines())
    fake.write_text("# c\n\n## ⭑ THE PROMPT — canonical\n\n" + body.replace("in ticks", "in points", 1)
                    .replace("TICKS, NOT POINTS", "POINTS, NOT TICKS") + "\n\nafter\n", "utf-8")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/check_prompt.py"), "--contract", str(fake)],
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert "DIFFERENT" in r.stdout


def test_extract_strips_quote_markers_and_emphasis():
    contract = ("intro\n## ⭑ THE PROMPT — canonical\nnote\n\n> **Bold** line\n>\n> *already traded*, `code`\n"
                ">     indented = 1\n\nafter\n> not part of it\n")
    assert extract_from_contract(contract) == "Bold line\n\nalready traded, `code`\n    indented = 1\n"


def test_extract_without_heading_raises():
    with pytest.raises(ValueError):
        extract_from_contract("# nothing here\n> quote\n")


def test_strip_emphasis_and_normalize():
    assert strip_emphasis("a **b** *c* d*e") == "a b c d*e"
    assert normalize("x  \r\ny\n\n\n") == "x\ny\n"


def test_cli_prompt_prints_prompt_and_fingerprint(cli):
    r = cli("prompt")
    assert r.returncode == 0 and r.stdout == load_prompt()
    r = cli("prompt", "--fingerprint")
    assert r.stdout.strip() == EXPECTED_FP
