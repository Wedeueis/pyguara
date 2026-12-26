"""Finding a game's entry point, for the commands that run or package it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = ["EntryPoint", "entry_point", "find_entry_point"]


@dataclass(frozen=True)
class EntryPoint:
    """What starts a game.

    Attributes:
        path: The file that is run.
        root: The folder its own modules are imported from: the script's, or
            the one a package is in.
        module: The package's dotted name, or None for a script.
    """

    path: Path
    root: Path
    module: str | None

    @property
    def name(self) -> str:
        """What to call the program: the package's name, or the script's."""
        return self.module.rpartition(".")[2] if self.module else self.path.stem


def entry_point(target: Path) -> EntryPoint:
    """Describe a script, a package's folder, or its `__main__.py`.

    Raises:
        ValueError: If the target is a folder that `python -m` could not run,
            or does not exist.
    """
    path = target.resolve()
    if path.is_dir():
        path = path / "__main__.py"
        if not path.is_file():
            raise ValueError(f"{target} has no __main__.py to run")
    elif not path.is_file():
        raise ValueError(f"{target} does not exist")
    if path.name != "__main__.py" or not (path.parent / "__init__.py").is_file():
        return EntryPoint(path=path, root=path.parent, module=None)
    root, names = path.parent.parent, [path.parent.name]
    while (root / "__init__.py").is_file():
        names.insert(0, root.name)
        root = root.parent
    return EntryPoint(path=path, root=root, module=".".join(names))


def find_entry_point(folder: Path) -> EntryPoint:
    """Find the entry point of the project in `folder`.

    That is `main.py`, or the one package with a `__main__.py`.

    Raises:
        ValueError: If there is neither, or several packages.
    """
    script = folder / "main.py"
    if script.is_file():
        return entry_point(script)
    packages = sorted(
        path.parent
        for path in folder.glob("*/__main__.py")
        if (path.parent / "__init__.py").is_file()
    )
    if len(packages) == 1:
        return entry_point(packages[0])
    found = ", ".join(package.name for package in packages)
    raise ValueError(
        f"{folder} has several packages that can be run ({found}); name one"
        if packages
        else f"{folder} has no main.py and no package with a __main__.py; name "
        f"the script or the package to run"
    )
