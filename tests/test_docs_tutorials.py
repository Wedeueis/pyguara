"""The tutorial guide shows the tutorials' own code.

A code block of `zero_to_hero.md` that opens with a file's path quotes that
file: every run of lines between two `...` stands in it, in order.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs" / "guides" / "zero_to_hero.md"
QUOTE = re.compile(r"```python\n# (examples/\S+\.py)\n(.*?)```", re.DOTALL)
QUOTES = QUOTE.findall(GUIDE.read_text(encoding="utf-8"))


def lines_of(text: str) -> list[str]:
    """Return the lines without their indentation, which a quote may drop."""
    return [line.strip() for line in text.strip("\n").split("\n")]


def runs(quote: str) -> list[list[str]]:
    """Split a quote where it leaves lines out."""
    found: list[list[str]] = [[]]
    for line in lines_of(quote):
        if line == "...":
            found.append([])
        else:
            found[-1].append(line)
    return found


@pytest.mark.unit
@pytest.mark.parametrize(
    ("path", "quote"), QUOTES, ids=[f"{i}-{p}" for i, (p, _) in enumerate(QUOTES)]
)
def test_a_quoted_file_still_says_it(path: str, quote: str) -> None:
    source = lines_of((ROOT / path).read_text(encoding="utf-8"))
    start = 0
    for run in runs(quote):
        at = next(
            (
                i
                for i in range(start, len(source) - len(run) + 1)
                if source[i : i + len(run)] == run
            ),
            None,
        )
        assert at is not None, f"{path} does not have, in this order: {run}"
        start = at + len(run)


@pytest.mark.unit
def test_the_guide_walks_through_every_tutorial() -> None:
    index = (ROOT / "examples" / "README.md").read_text(encoding="utf-8")
    tutorials = re.findall(r"### \[(\w+)\]\(\S+\) - Module", index)
    text = GUIDE.read_text(encoding="utf-8")
    assert tutorials
    assert [name for name in tutorials if f"examples/{name}/main.py" not in text] == []
