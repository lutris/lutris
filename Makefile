# Developer tasks for the Lutris source tree.
#
# Release, packaging and upload automation lives in packaging/Makefile and is
# run from the repository root (so debuild/git-buildpackage find ./debian) as:
#
#     make -f packaging/Makefile <target>
#
# Run `make help` to list the common developer targets.

PYTHON:=$(shell which python3)
PIP:=$(PYTHON) -m pip

.DEFAULT_GOAL := help

# None of these targets builds a file of its own name; without this, a stray
# file called 'test' or 'check' would make that target silently do nothing.
.PHONY: help test cover smoke req-python install-hooks dev-ruff dev style format check \
	ruff_lint syntax-compat annotation-compat po-check mypy mypy-reset-baseline appimage \
	sc styles checks

help:
	@echo "Common developer tasks:"
	@echo "  make dev            Install development dependencies"
	@echo "  make dev-ruff       Install only the pinned Ruff version"
	@echo "  make test           Run the unit test suite"
	@echo "  make smoke          Run the end-to-end release smoke test"
	@echo "  make cover          Run the test suite with a coverage report"
	@echo "  make check          Run every static-analysis check"
	@echo "  make style          Check code formatting (ruff format --check)"
	@echo "  make format         Auto-format code and sort imports"
	@echo "  make mypy           Run mypy against the baseline"
	@echo "  make appimage       Build the AppImage"
	@echo "  make bigpicture     Build the Big Picture interface (needs Rust)"
	@echo "  make install-hooks  Install the git pre-commit hook"
	@echo
	@echo "Release/packaging tasks: make -f packaging/Makefile help"

# ======
# Tests
# ======

test:
	rm tests/fixtures/pga.db -f
	nose2

cover:
	rm tests/fixtures/pga.db -f
	rm tests/coverage/ -rf
	nose2 --with-coverage --cover-package=lutris --cover-html --cover-html-dir=tests/coverage

# End-to-end checks against a throwaway profile: a fresh install and an
# upgrade of an existing one. Needs a display for the game launch checks
# (use `xvfb-run -a` when there is none).
smoke:
	utils/release-smoke-test.sh

# ==================
# Environment setup
# ==================

req-python:
	pip3 install PyYAML lxml requests Pillow setproctitle distro dbus-python evdev \
	 PyGObject pypresence moddb

install-hooks:
	ln -sf -t .git/hooks/ ../../.hooks/pre-commit

dev-ruff:
	pip3 install ruff==0.12.1

dev: install-hooks dev-ruff
	pip3 install mypy==1.16.1 mypy-baseline nose2 types-requests types-PyYAML
	pip3 install 'pygobject-stubs>=2.18.0' --no-cache-dir --config-settings=config=Gtk3,Gdk3,Soup2

# ============
# Style checks
# ============

style:
	ruff format . --check

format:
	ruff check --select I --fix
	ruff format .

# ===============
# Static analysis
# ===============

check: ruff_lint mypy syntax-compat annotation-compat po-check

ruff_lint:
	ruff check .

syntax-compat:
	python3 -m compileall -q lutris/

annotation-compat:
	python3 utils/check_annotations.py

po-check:
	@for f in po/*.po; do msgfmt --check "$$f" -o /dev/null; done

mypy:
	mypy . --python-version 3.10 --install-types --non-interactive 2>&1 | mypy-baseline filter

mypy-reset-baseline:  # Add new typing errors to mypy. Use sparingly.
	mypy . --python-version 3.10 --install-types --non-interactive 2>&1 | mypy-baseline sync

# =====================
# Big Picture interface
# =====================

# The Big Picture interface is a Rust program that Lutris starts on demand.
# When run from the source tree, Lutris picks up the build made here.
# (Phony, as there is a directory called bigpicture: make would take that
# for the target, already built.)
.PHONY: bigpicture bigpicture-check
bigpicture:
	cargo build --release --locked --manifest-path bigpicture/Cargo.toml

bigpicture-check:
	cargo fmt --manifest-path bigpicture/Cargo.toml -- --check
	cargo clippy --release --locked --manifest-path bigpicture/Cargo.toml -- -D warnings
	cargo test --release --locked --manifest-path bigpicture/Cargo.toml

# ==============================
# Packaging (developer-facing)
# ==============================

appimage:
	utils/appimage/build.sh

# =============
# Abbreviations
# =============

sc: style check
styles: style
checks: check
