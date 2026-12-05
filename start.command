#!/bin/sh
# Double-click in Finder to start Job Search Assistant on a Mac (or run ./start.command in Terminal).
cd "$(dirname "$0")" || exit 1
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python jobhunt.py "$@"
elif command -v python3 >/dev/null 2>&1; then
  exec python3 jobhunt.py "$@"
else
  echo "Python 3 is not installed. Get it from https://www.python.org/downloads/ and double-click start.command again."
fi
