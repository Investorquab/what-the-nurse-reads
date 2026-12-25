#!/usr/bin/env bash
# Everything that must pass before a commit.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PY:-.venv/bin/python}
"$PY" -m ruff check .
"$PY" -m ruff format --check .
"$PY" -m pytest -q
