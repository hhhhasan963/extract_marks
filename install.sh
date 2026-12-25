#!/usr/bin/env bash
set -e
set -o pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

# Offline install when a wheels/ folder exists (see make_offline_bundle.sh), otherwise from PyPI.
PIP_ARGS=(--user -r requirements-local.txt)
if [ -d wheels ]; then
    echo "Using local wheels/ folder (no internet needed)."
    PIP_ARGS=(--no-index --find-links wheels "${PIP_ARGS[@]}")
fi

# Install into the current user's global Python site-packages (no virtualenv).
log="$(mktemp)"
trap 'rm -f "$log"' EXIT
if ! "$PYTHON" -m pip install "${PIP_ARGS[@]}" 2>&1 | tee "$log"; then
    if grep -qi "externally-managed" "$log"; then
        echo
        echo "pip rejected installation (Fedora's externally-managed Python policy)."
        echo "Retrying in the user site-packages with --break-system-packages."
        "$PYTHON" -m pip install --break-system-packages "${PIP_ARGS[@]}"
    else
        echo
        echo "Python package installation failed (not an externally-managed error); see the pip output above." >&2
        exit 1
    fi
fi

if [ -f frontend/dist/index.html ]; then
    echo "frontend/dist is present; Node.js is not needed."
else
    command -v npm >/dev/null || { echo "frontend/dist is missing and npm was not found. Build it once on a machine with Node.js: cd frontend && npm install && npm run build" >&2; exit 1; }
    (cd frontend && npm install && npm run build)
fi
echo "Installation complete. Run: python3 start.py"
