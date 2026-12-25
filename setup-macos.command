#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
script="$(dirname "$0")/scripts/setup_codex.py"
result=1
found=no
for python in python3 python3.15 python3.14 python3.13 python3.12 python3.11 \
    "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3" \
    /opt/homebrew/opt/python@3.*/libexec/bin/python3 /usr/local/opt/python@3.*/libexec/bin/python3; do
    if "$python" -B -c 'import sys; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
        found=yes
        "$python" -B "$script"
        result=$?
        break
    fi
done
if [ "$found" = no ]; then
    echo "Please install Python 3.11 or later from https://www.python.org/downloads/ and retry."
fi
if [ -t 0 ]; then read -r -p "Press Return to close..."; fi
exit "$result"
