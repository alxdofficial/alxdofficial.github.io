#!/usr/bin/env bash
set -euo pipefail
BASE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3.12}"
"$PYTHON" -m venv "$BASE/.venv"
"$BASE/.venv/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.14.1+cpu'
"$BASE/.venv/bin/python" -m pip install -r "$BASE/requirements-cpu.lock.txt"
"$BASE/.venv/bin/python" -m pip check
"$BASE/.venv/bin/python" "$BASE/prefetch_assets.py"
printf '\nAnna preset setup completed. Rendering runs offline.\n'
