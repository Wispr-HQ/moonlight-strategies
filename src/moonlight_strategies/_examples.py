"""Find the example strategy files shipped with the kit.

The wheel carries the repo's examples/ folder as moonlight_strategies/examples/. When the
kit runs from a source checkout (for example an editable install), the repo's examples/
folder is used instead. Both are the same files.
"""

from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path


def examples_dir() -> Path:
    """The folder holding the example strategy files."""
    packaged = resources.files(__package__) / "examples"
    if packaged.is_dir():
        return Path(str(packaged))
    repo = Path(__file__).resolve().parents[2] / "examples"
    if repo.is_dir():
        return repo
    raise FileNotFoundError("The example strategy files were not found in this installation of moonlight-strategies.")


def example_files() -> list[Path]:
    """The example strategy files, sorted by name."""
    return sorted(examples_dir().glob("*.py"))


def copy_examples(out: str | Path, force: bool = False) -> tuple[list[Path], list[Path]]:
    """Copy the example files into `out`. Returns (written, skipped_because_they_exist).

    Nothing is written if any target file exists and `force` is false.
    """
    out = Path(out)
    files = example_files()
    targets = [(src, out / src.name) for src in files]
    existing = [dst for _, dst in targets if dst.exists()]
    if existing and not force:
        return [], existing
    out.mkdir(parents=True, exist_ok=True)
    for src, dst in targets:
        shutil.copyfile(src, dst)
    return [dst for _, dst in targets], []
