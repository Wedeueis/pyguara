"""What a user of the command line reads: every command's help."""

from __future__ import annotations

from collections.abc import Iterator

import click
import pytest
from click.testing import CliRunner

from pyguara.cli import main


def _commands(
    group: click.Group, path: tuple[str, ...] = ()
) -> Iterator[tuple[str, ...]]:
    """Every command under `group`, as the words that reach it."""
    for name, command in group.commands.items():
        yield (*path, name)
        if isinstance(command, click.Group):
            yield from _commands(command, (*path, name))


@pytest.mark.parametrize("words", list(_commands(main)), ids=" ".join)
def test_help_shows_no_docstring_sections(words: tuple[str, ...]) -> None:
    """Click prints the docstring, so a section for developers would show."""
    result = CliRunner().invoke(main, [*words, "--help"])

    assert result.exit_code == 0, result.output
    for heading in ("Args:", "Returns:", "Raises:"):
        assert heading not in result.output
