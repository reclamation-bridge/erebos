.PHONY: help venv install install-dev test lint format clean run

# Everything runs through the project venv, never a bare `pip`/`pytest` from PATH
# (the old targets used `pip install --break-system-packages`, which installed into
# ~/.local and left .venv empty). Override with: make VENV=/path/to/venv ...
VENV ?= .venv
PY   := $(VENV)/bin/python

help:
	@echo "Erebos - Development Tasks"
	@echo ""
	@echo "Available targets (all use $(VENV)):"
	@echo "  venv         - Create $(VENV) if it doesn't exist"
	@echo "  install      - Install package (editable) into $(VENV)"
	@echo "  install-dev  - Install with dev + cloud extras (tests need both)"
	@echo "  test         - Run test suite with coverage"
	@echo "  lint         - Run linters (black check, pylint, mypy)"
	@echo "  format       - Auto-format code with black"
	@echo "  clean        - Remove build artifacts and caches (keeps $(VENV))"
	@echo "  run          - Run prototype CLI"
	@echo ""

$(PY):
	python3 -m venv $(VENV)
	$(PY) -m pip install -U pip

venv: $(PY)

install: $(PY)
	$(PY) -m pip install -e .

install-dev: $(PY)
	$(PY) -m pip install -e ".[dev,cloud]"

test: $(PY)
	$(PY) -m pytest

lint: $(PY)
	@echo "Running black (check only)..."
	$(PY) -m black --check erebos tests
	@echo ""
	@echo "Running pylint..."
	$(PY) -m pylint erebos
	@echo ""
	@echo "Running mypy..."
	$(PY) -m mypy erebos

format: $(PY)
	$(PY) -m black erebos tests

clean:
	rm -rf build/
	rm -rf dist/
	rm -rf *.egg-info
	rm -rf .pytest_cache
	rm -rf .mypy_cache
	rm -rf .coverage
	rm -rf htmlcov/
	find . -path ./$(VENV) -prune -o -type d -name __pycache__ -exec rm -rf {} +
	find . -path ./$(VENV) -prune -o -type f -name "*.pyc" -delete

run: $(PY)
	$(PY) prototype_cli.py
