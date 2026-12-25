#!/usr/bin/env bash
# يُشغَّل على جهاز متصل بالإنترنت وبنفس نظام التشغيل وإصدار Python (3.12+) الذي سيعمل عليه التطبيق.
set -e
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
"$PYTHON" -m pip download -r requirements-local.txt -d wheels/
echo
echo "Done: wheels/ holds every Python package."
echo "Copy the whole project folder (with wheels/ and frontend/dist) to the offline machine, then run: ./install.sh"
echo "(install.sh uses wheels/ automatically; manual equivalent:"
echo "  python3 -m pip install --no-index --find-links wheels -r requirements-local.txt )"
