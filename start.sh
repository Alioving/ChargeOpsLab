#!/bin/bash
set -eu
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
# macOS ships an old python3, so prefer 3.12 when it is installed
if [ -z "${PYTHON:-}" ] && command -v python3.12 >/dev/null; then PY=python3.12; fi
"$PY" -c 'import sys; assert sys.version_info >= (3,10), "Install Python 3.12 or newer first"'
if [ ! -x .venv/bin/python ]; then "$PY" -m venv .venv; fi
if ! cmp -s requirements.txt .venv/installed.txt; then
  .venv/bin/python -m pip install -r requirements.txt
  cp requirements.txt .venv/installed.txt
fi
exec .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port "${PORT:-8000}"
