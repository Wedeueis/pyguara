"""The seam that finds the compiled extension, which the engine requires.

A broken lookup or a wrong search path looks the same as "no extension
here", and the engine then refuses to start. So the search itself is
tested, independently of whether this checkout built anything.

`test_the_repository_root_is_the_repository_root` is the test that
catches a wrong root: it asserts the derived root is a PyGuara checkout
and never asks about the extension.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pyguara import native


@pytest.fixture(autouse=True)
def _fresh_lookup() -> object:
    """Forget the cached lookup around each test, which may patch it."""
    native.reset_lookup()
    yield
    native.reset_lookup()


class TestTheSearchPath:
    def test_the_repository_root_is_the_repository_root(self) -> None:
        """One assertion that would have caught the move immediately."""
        assert (native._repository_root() / "pyproject.toml").is_file(), (
            f"the derived root {native._repository_root()} is not a PyGuara "
            f"checkout, so the library search below cannot find anything"
        )

    def test_the_module_name_matches_the_one_maturin_installs(self) -> None:
        """Two files spell this name, and a mismatch is silent.

        `pyproject.toml` decides where maturin puts the extension inside
        the wheel and `native.py` decides what to import. Change one and
        the import fails, the `target/` library answers instead, every
        test here still passes in a checkout -- and an installed PyGuara,
        which has no `target/`, cannot start.
        """
        config = tomllib.loads(
            (native._repository_root() / "pyproject.toml").read_text()
        )

        assert config["tool"]["maturin"]["module-name"] == native._MODULE_NAME

    def test_an_installed_extension_wins_over_a_cargo_build(self) -> None:
        """Which matters because the two can disagree.

        `uv sync` installs the extension into the package; a later
        `cargo build --release` writes a *different*, newer library under
        `target/` that is then never loaded. Asserting the order here is
        what makes that documented rather than discovered -- the fix is
        `maturin develop`, not another `cargo build`.
        """
        if importlib.util.find_spec(native._MODULE_NAME) is None:
            pytest.skip("nothing installed; only a cargo build could answer")
        from_cargo = [path for path in native._candidate_paths() if path.exists()]
        if not from_cargo:
            pytest.skip("no cargo build present to lose the race")

        native.reset_lookup()
        source = native.status()["source"]

        assert source is not None
        assert Path(source) not in from_cargo, (
            f"{source} is the `target/` library, but an installed "
            f"extension exists and should have won"
        )

    def test_a_library_on_disk_is_actually_loaded(self) -> None:
        """A library that exists and is not loaded is a bug, not an absence.

        Distinguishes "there is no extension" from "there is one at a path
        we derived, and we failed to use it" -- a stale build, an ABI
        mismatch, a rename in the crate.

        It does not catch a wrong search root: nothing exists at a
        wrong path, so this skips. The module docstring says which test
        does.
        """
        present = [path for path in native._candidate_paths() if path.exists()]
        if not present:
            pytest.skip("no compiled library in this checkout")

        native.reset_lookup()

        assert native.native_module() is not None, (
            f"{present[0]} exists but was not loaded"
        )


class TestAMissingExtension:
    """Simulated with `sys.modules`, which `import_module` consults first."""

    @pytest.fixture
    def missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(sys.modules, native._MODULE_NAME, None)  # type: ignore[arg-type]
        monkeypatch.setattr(native, "_candidate_paths", lambda: [])
        native.reset_lookup()

    def test_the_lookup_reports_none(self, missing: None) -> None:
        assert native.native_module() is None

    def test_requiring_it_names_what_needed_it(self, missing: None) -> None:
        with pytest.raises(RuntimeError, match="SpatialHash needs the native"):
            native.require_extension("SpatialHash")

    def test_the_engine_refuses_to_start(
        self, missing: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """At bootstrap, not at whatever is built first."""
        from pyguara.application.bootstrap import create_headless_application

        monkeypatch.chdir(tmp_path)
        with pytest.raises(RuntimeError, match="PyGuara needs the native"):
            create_headless_application()

    def test_the_report_says_so(self, missing: None) -> None:
        assert native.describe() == "native extension: not found"
        assert native.status() == {"loaded": False, "source": None, "version": None}


class TestTheReport:
    def test_it_names_where_the_library_came_from(self) -> None:
        native.require_extension("this test")
        status = native.status()
        assert status["loaded"] is True
        assert status["source"]
        assert native.describe() == f"native extension: {status['source']}"

    def test_the_store_is_the_one_a_replay_records(self) -> None:
        assert native.store_name() == native.STORE_NAME == "native"

    def test_the_old_switch_is_gone(self) -> None:
        """A config or environment variable naming it does nothing now."""
        for name in ("NativeAcceleration", "configure", "in_use", "resolved"):
            assert not hasattr(native, name), name


def test_importing_the_engine_without_the_extension_says_how_to_build_it() -> None:
    """`Vector2` lives in the extension, so the first import needs it.

    That import is the earliest point anything can fail, so the error
    there has to be the one that names the fix.
    """
    script = """
import sys
sys.modules["pyguara.pyguara_core_rs"] = None
import pyguara.native as native
native._candidate_paths = lambda: []
try:
    import pyguara.common.types
except RuntimeError as error:
    print("REFUSED", "Vector2" in str(error), "make native" in str(error))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "REFUSED True True" in result.stdout


class TestLookingItUp:
    """The lookup itself, with the import and the files stood in for."""

    def test_threads_that_ask_at_once_all_get_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One used to be told there was no extension while another was still
        importing it."""
        found = object()

        def slow_import(name: str) -> object:
            time.sleep(0.05)
            return found

        native.reset_lookup()
        monkeypatch.setattr(native.importlib, "import_module", slow_import)
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda _: native.native_module(), range(8)))

        assert all(answer is found for answer in answers)

    @pytest.mark.parametrize(
        ("platform", "names"),
        [
            ("linux", ("libpyguara_core_rs.so", "pyguara_core_rs.so")),
            ("darwin", ("libpyguara_core_rs.dylib", "pyguara_core_rs.so")),
            ("win32", ("pyguara_core_rs.dll", "pyguara_core_rs.pyd")),
        ],
    )
    def test_cargo_s_library_is_looked_for_by_its_platform_s_name(
        self, platform: str, names: tuple[str, str]
    ) -> None:
        assert native._library_names(platform) == names

    @pytest.mark.parametrize("suffix", [".so", ".dylib", ".dll", ".pyd"])
    def test_what_a_broken_library_said_is_in_the_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, suffix: str
    ) -> None:
        broken = tmp_path / f"libbroken{suffix}"
        broken.write_bytes(b"not a library")
        monkeypatch.setitem(sys.modules, native._MODULE_NAME, None)  # type: ignore[arg-type]
        monkeypatch.setattr(native, "_candidate_paths", lambda: [broken])
        native.reset_lookup()

        with pytest.raises(RuntimeError, match="would not load") as raised:
            native.require_extension("A test")
        assert f"{broken}: ImportError" in str(raised.value)

    def test_an_installed_extension_that_does_not_link_says_so(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken_import(name: str) -> object:
            raise ImportError("undefined symbol: PyWhatever")

        monkeypatch.setattr(native.importlib, "import_module", broken_import)
        monkeypatch.setattr(native, "_candidate_paths", lambda: [])
        native.reset_lookup()

        with pytest.raises(RuntimeError, match="undefined symbol: PyWhatever"):
            native.require_extension("A test")

    def test_a_build_of_another_version_is_called_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert native.status()["version"] == importlib.metadata.version("pyguara")
        assert "rebuild" not in native.describe()

        monkeypatch.setattr(native, "_package_version", lambda: "99.0.0")

        assert "99.0.0; rebuild it" in native.describe()
