# Makefile for Pyguara

.PHONY: help install native test test-unit test-integration test-performance perf-guard benchmark coverage coverage-check lint lint-rust test-rust format format-check type-check clean clean-all docs-build docs-serve run version ci pre-commit-install build

# --- Default ---
help:  ## Show this help message
	@echo "PyGuara Development Commands:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-25s\033[0m %s\n", $$1, $$2}'

# --- Installation ---
install:  ## Install ALL dependencies (core, dev, docs, benchmark)
	uv sync --all-extras

# `--release` is not optional. `maturin develop` defaults to a debug
# build, which is slower than the Python implementations it is supposed to
# replace and fails every guard in `tests/performance/`. `uv sync` already
# builds a release extension; this is for rebuilding after editing Rust,
# because an installed library outranks anything a bare `cargo build`
# leaves in `target/`.
native:  ## Rebuild the native extension in place (release profile)
	uv run maturin develop --release

pre-commit-install: ## Install git hooks
	uv run pre-commit install

# --- Development ---
DEMO ?= guara_falcao

run:  ## Run a demo: make run DEMO=guara_falcao
	uv run python -m examples.$(DEMO).main

version:  ## Show current version
	uv run python -c "from pyguara import __version__; print(__version__)"

# --- Build & Distribution ---
build:  ## Build the package (sdist and wheel)
	uv build

# --- Testing ---
# Tests run on every core: one worker per CPU halves the suite. `loadgroup`
# keeps tests marked `xdist_group` on one worker, in file order, for the few
# that check what an earlier test left behind. Performance runs stay serial,
# since parallel workers skew their timings. Override for one serial run
# with `make test PARALLEL=`.
PARALLEL ?= -n auto --dist loadgroup

test:  ## Run standard tests (skips slow/perf)
	uv run pytest $(PARALLEL) -m "not performance and not slow"

test-unit:  ## Run fast unit tests
	uv run pytest $(PARALLEL) tests/ examples/ -m "not slow and not integration"

perf-guard:  ## Run the complexity-class guards (cheap; no wall-clock asserts)
	uv run pytest -m "performance and not slow" --no-cov

test-integration:  ## Run integration tests
	uv run pytest tests/integration/

test-performance:  ## Run every performance test, guards and full sweeps
	uv run pytest -m performance --no-cov

benchmark:  ## Run the full sweep (feeds docs/guides/performance.md)
	uv run pytest -m performance --benchmark-only --benchmark-sort=name --no-cov

coverage:  ## Generate coverage report
	uv run pytest $(PARALLEL) -m "not performance" --cov=pyguara --cov-report=html --cov-report=term

coverage-check:  ## Fail if coverage is below 60%
	uv run pytest $(PARALLEL) -m "not performance" --cov=pyguara --cov-report=term --cov-report=xml --cov-fail-under=60

# --- Code Quality ---
lint:  ## Check code style and docstring content
	uv run ruff check .
	uv run python tools/check_docstrings.py
	uv run python tools/native_stubs.py --check

# The unit tests of the crate itself, for what Python cannot reach: the audio
# thread's half of the mixer, and that it neither locks nor allocates. The test
# program links the environment's Python, which is not on the loader's path.
test-rust: PYLIB = $(shell uv run --no-sync python -c "import sysconfig; print(sysconfig.get_config_var('LIBDIR') or '')")
test-rust:  ## Run the Rust crate's unit tests
	PYO3_PYTHON="$$(uv run --no-sync python -c 'import sys; print(sys.executable)')" \
	LD_LIBRARY_PATH="$(PYLIB):$$LD_LIBRARY_PATH" \
	cargo test --lib --no-default-features --features audio-output,gamepads

lint-rust:  ## Check that every unsafe block in the Rust crate says why it is sound
	cargo clippy --release --all-features -- -A clippy::all -D clippy::undocumented_unsafe_blocks

format:  ## Format code
	uv run ruff format .

format-check:  ## Verify formatting (for CI)
	uv run ruff format --check .

type-check:  ## Run static type analysis
	uv run mypy pyguara

# --- Documentation ---
docs-build:  ## Build documentation site
	uv run mkdocs build

docs-serve:  ## Live preview of docs
	uv run mkdocs serve

docs-deploy:  ## Deploy documentation to GitHub Pages
	uv run mkdocs gh-deploy --force

# --- Cleanup ---
clean:  ## Clean standard build artifacts
	rm -rf build/ dist/ *.egg-info .pytest_cache .mypy_cache .coverage htmlcov .tox
	find . -type d -name "__pycache__" -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete

clean-all: clean ## Clean everything (including venv and logs)
	rm -rf .venv .ruff_cache site/ logs/ temp/
	@echo "Deep clean complete."

# --- CI Pipeline ---
ci: format-check lint type-check test-unit perf-guard coverage-check build ## Run full local CI pipeline
