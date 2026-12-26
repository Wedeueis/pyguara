"""Write `pyguara/pyguara_core_rs.pyi`, the extension's types for mypy.

    uv run python tools/native_stubs.py          # write it
    uv run python tools/native_stubs.py --check  # fail if it is out of date

Read from the Rust sources, where the signatures are. A Rust type with no
obvious Python one becomes `Any`.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "rust" / "src"
STUB = ROOT / "pyguara" / "pyguara_core_rs.pyi"

HEADER = '''\
"""The native extension's types. Written by `tools/native_stubs.py`."""

from collections.abc import {abc}
from typing import {typing}

from pyguara.common.types import Vector2 as Vector2

'''


def header(body: str) -> str:
    """Return the top of the stub, importing only the names `body` uses."""

    def used(*names: str) -> str:
        return ", ".join(name for name in names if re.search(rf"\b{name}\b", body))

    return HEADER.format(abc=used("Iterator", "Sequence"), typing=used("Any", "Self"))


_PLAIN = {
    "()": "None",
    "bool": "bool",
    "str": "str",
    "String": "str",
    "char": "str",
    "PathBuf": "str",
    "PyBytes": "bytes",
    "PyList": "list[Any]",
    "PyTuple": "tuple[Any, ...]",
    "PyDict": "dict[Any, Any]",
    "PyFloat": "float",
    "PyIterator": "Iterator[Any]",
    "PyType": "type",
    "PyAny": "Any",
    "Self": "Self",
    # A `Vector2` or any pair of numbers, and what the operators return.
    "Pair": "Any",
    "Point": "Vector2",
}
_NUMBER = re.compile(r"(f32|f64)|([iu](?:8|16|32|64|128|size))")
_DECLARED_ELSEWHERE = {"Vector2"}
"""Classes the engine describes to mypy itself."""


@dataclass
class Function:
    """One function or method as the stub shows it."""

    name: str
    arguments: list[str]
    returns: str
    decorators: list[str] = field(default_factory=list)

    def lines(self, indent: str) -> list[str]:
        """Return the stub's lines for it."""
        made = [f"{indent}{decorator}" for decorator in self.decorators]
        listed = ", ".join(self.arguments)
        made.append(f"{indent}def {self.name}({listed}) -> {self.returns}: ...")
        return made


def split(text: str) -> list[str]:
    """Split at the commas that are not inside brackets."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(text):
        if char in "(<[":
            depth += 1
        elif char == ")" or char == "]" or (char == ">" and text[index - 1] != "-"):
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def closing(text: str, start: int) -> int:
    """Return where the bracket opened at `start` closes.

    Raises:
        ValueError: If nothing closes it.
    """
    pairs = {"(": ")", "{": "}", "[": "]"}
    opens, closes = text[start], pairs[text[start]]
    depth = 0
    for index in range(start, len(text)):
        depth += (text[index] == opens) - (text[index] == closes)
        if depth == 0:
            return index
    raise ValueError(f"nothing closes {text[start : start + 40]!r}")


class Source:
    """The Rust sources, read for what they expose to Python."""

    def __init__(self) -> None:
        """Read every file, without its comments."""
        files = sorted(SOURCES.rglob("*.rs"))
        text = "\n".join(path.read_text(encoding="utf-8") for path in files)
        text = re.sub(r"//[^\n]*", "", text)
        self.text = re.sub(r'(?<=")(?:[^"\\\n]|\\.)*(?=")', self._keep_names, text)
        self.aliases = dict(
            re.findall(r"\btype (\w+)(?:<[^=]*>)? = ([^;]+);", self.text)
        )
        self.classes: dict[str, str] = {}
        for match in re.finditer(
            r"#\[pyclass(\([^\]]*\))?\]((?:\s*#\[[^\]]*\])*)\s*(?:pub )?struct (\w+)",
            self.text,
        ):
            named = re.search(r'name = "(\w+)"', match[1] or "")
            self.classes[match[3]] = named[1] if named else match[3]

    @staticmethod
    def _keep_names(match: re.Match[str]) -> str:
        """Blank a string literal that could hold a brace or a comma."""
        return match[0] if re.fullmatch(r"\w*", match[0]) else ""

    def python_type(self, rust: str, argument: bool, owner: str = "") -> str:
        """Translate a Rust type.

        Args:
            rust: The type as written.
            argument: Whether Python passes it, so any sequence will do.
            owner: The class it is in, for `Self`.
        """
        rust = re.sub(r"&(?:'\w+ )?(?:mut )?", "", rust.strip()).strip()
        rust = re.sub(r"^(?:\w+::)+", "", rust)
        if rust in _PLAIN:
            return _PLAIN[rust]
        number = _NUMBER.fullmatch(rust)
        if number:
            return "float" if number[1] else "int"
        if rust in self.classes:
            return self.classes[rust]
        if rust in ("[u8]", "Vec<u8>"):
            return "bytes"
        array = re.fullmatch(r"\[(.+); *\w+\]|\[(.+)\]", rust, re.S)
        generic = re.fullmatch(r"(\w+)<(.*)>", rust, re.S)
        if array or (generic and generic[1] == "Vec"):
            inside = (array[1] or array[2]) if array else generic[2]  # type: ignore[index]
            item = self.python_type(inside, argument, owner)
            return f"{'Sequence' if argument else 'list'}[{item}]"
        if generic:
            inside = split(generic[2])
            inside = [part for part in inside if not part.startswith("'")]
            if generic[1] == "Option":
                return f"{self.python_type(inside[0], argument, owner)} | None"
            if generic[1] in ("PyResult", "Bound", "Py", "PyRef", "PyRefMut"):
                return self.python_type(inside[0], argument, owner)
            if generic[1] == "HashMap":
                key, value = (self.python_type(p, argument, owner) for p in inside)
                return f"dict[{key}, {value}]"
        if rust.startswith("("):
            items = [self.python_type(p, argument, owner) for p in split(rust[1:-1])]
            return f"tuple[{', '.join(items)}]"
        name = generic[1] if generic else rust
        if name in self.aliases:
            return self.python_type(self.aliases[name], argument, owner)
        return "Any"

    def function(self, attributes: str, start: int, owner: str = "") -> Function:
        """Read the function whose `fn` is at `start`."""
        head = re.compile(r"fn (\w+)(<[^>]*>)?\s*").match(self.text, start)
        assert head is not None
        open_at = head.end()
        close_at = closing(self.text, open_at)
        after = self.text[close_at + 1 : self.text.index("{", close_at)]
        returned = re.search(r"->\s*(.+?)\s*(?:where\b.*)?$", after, re.S)
        renamed = re.search(r'name = "(\w+)"', attributes)
        name = renamed[1] if renamed else head[1]

        defaults: dict[str, str] = {}
        shown = re.search(r"signature = \(", attributes)
        markers: list[str] = []
        if shown:
            at = shown.end() - 1
            for part in split(attributes[at + 1 : closing(attributes, at)]):
                key, _, value = part.partition("=")
                markers.append(key.strip())
                if value:
                    defaults[key.strip()] = "..."
        takes: dict[str, str] = {}
        own = False
        for part in split(self.text[open_at + 1 : close_at]):
            if re.match(r"&?(?:'\w+ )?(?:mut )?self\b|slf\b", part):
                own = True
                continue
            key, _, kind = part.partition(":")
            key = key.removeprefix("mut ").strip()
            if key == "slf" or "Python<" in kind or "PyType" in kind:
                own = own or key == "slf"
                continue
            takes[key.lstrip("_")] = self.python_type(kind, True, owner)
        order = markers or list(takes)
        arguments = [
            key
            if key in ("*", "/")
            else f"{key}: {takes.get(key.lstrip('_*'), 'Any')}"
            + (" = ..." if key in defaults else "")
            for key in order
        ]
        returns = (
            self.python_type(returned[1], False, owner)
            if returned is not None
            else "None"
        )

        decorators: list[str] = []
        if owner:
            if "#[new]" in attributes:
                name, returns, own = "__init__", "None", True
            elif "#[staticmethod]" in attributes:
                decorators.append("@staticmethod")
                own = False
            elif "#[classmethod]" in attributes:
                decorators.append("@classmethod")
                arguments.insert(0, "cls")
                own = False
            elif "#[getter" in attributes:
                decorators.append("@property")
                own = True
            elif "#[setter" in attributes:
                name = name.removeprefix("set_")
                decorators.append(f"@{name}.setter")
                own = True
            else:
                own = True
            if own:
                arguments.insert(0, "self")
        returns = returns.replace("Self", self.classes[owner]) if owner else returns
        return Function(name, arguments, returns, decorators)

    def functions_in(self, start: int, end: int, owner: str = "") -> list[Function]:
        """Read every function declared directly in a block."""
        found = []
        at = start
        declares = re.compile(
            r"((?:#\[(?:[^\[\]]|\[[^\]]*\])*\]\s*)*)(?:pub(?:\(\w+\))? )?(fn \w+)"
        )
        while (match := declares.search(self.text, at, end)) is not None:
            found.append(self.function(match[1], match.start(2), owner))
            brackets = self.text.index("(", match.end())
            body = self.text.index("{", closing(self.text, brackets))
            at = closing(self.text, body) + 1
        return found

    def stub(self) -> str:
        """Return the whole stub, unformatted."""
        bodies: dict[str, list[Function]] = {name: [] for name in self.classes}
        for match in re.finditer(r"#\[pymethods\]\s*impl (\w+)\s*\{", self.text):
            open_at = match.end() - 1
            bodies[match[1]].extend(
                self.functions_in(open_at + 1, closing(self.text, open_at), match[1])
            )
        lines: list[str] = []
        for match in re.finditer(r"#\[pyfunction\]", self.text):
            declared = re.compile(
                r"((?:\s*#\[[^\n]*\]\s*)*)\s*(?:pub(?:\(\w+\))? )?(fn \w+)"
            ).match(self.text, match.end())
            assert declared is not None
            lines += self.function(declared[1], declared.start(2)).lines("")
        for constant in re.findall(r'module\.add\(\s*"(\w+)"', self.text):
            lines.append(f"{constant}: Any")
        for rust, functions in bodies.items():
            if self.classes[rust] in _DECLARED_ELSEWHERE:
                continue
            lines.append(f"\nclass {self.classes[rust]}:")
            for name, kind in self._fields(rust) + self._constants(rust):
                lines.append(f"    {name}: {self.python_type(kind, False)}")
            # A setter must follow its getter.
            functions.sort(key=lambda f: (f.name, ".setter" in "".join(f.decorators)))
            for function in functions:
                lines += function.lines("    ")
            if not functions:
                lines.append("    ...")
        body = "\n".join(lines) + "\n"
        return header(body) + body

    def _constants(self, rust: str) -> list[tuple[str, str]]:
        """Return the class attributes declared among its methods."""
        found = []
        for match in re.finditer(rf"impl {rust}\s*\{{", self.text):
            body = self.text[match.end() : closing(self.text, match.end() - 1)]
            found += re.findall(r"#\[classattr\]\s*const (\w+): (\w+)", body)
        return found

    def _fields(self, rust: str) -> list[tuple[str, str]]:
        """Return the struct's fields that Python can read."""
        match = re.search(rf"struct {rust}\s*\{{", self.text)
        if match is None:
            return []
        body = self.text[match.end() : closing(self.text, match.end() - 1)]
        return re.findall(r"#\[pyo3\(get[^\]]*\]\s*(?:pub )?(\w+): ([^,\n]+),", body)


def main() -> int:
    """Write the stub, or check that it is what the sources say."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    options = parser.parse_args()

    made = subprocess.run(  # noqa: S603 - the project's own formatter
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", str(STUB), "-"],
        input=Source().stub(),
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout
    if options.check:
        if STUB.exists() and STUB.read_text(encoding="utf-8") == made:
            return 0
        print(f"{STUB.relative_to(ROOT)} is out of date: run tools/native_stubs.py")
        return 1
    STUB.write_text(made, encoding="utf-8")
    print(f"wrote {STUB.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
