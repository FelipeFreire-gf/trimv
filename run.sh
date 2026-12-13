#!/bin/sh
# Executa o TrimV a partir do código-fonte no Linux.
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt || exit 1
fi
[ -x bin/ffmpeg ] || .venv/bin/python setup_deps.py || exit 1
exec .venv/bin/python main.py "$@"
