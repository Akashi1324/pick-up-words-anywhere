#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "Set up Python first. Follow the three commands under 'Start on a Mac' in README.md."
  exit 1
fi
exec .venv/bin/python server.py --open
