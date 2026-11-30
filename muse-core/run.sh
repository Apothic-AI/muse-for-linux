#!/bin/sh
# Run muse-core (ACP over stdio).
#
# Prefers the dedicated venv at ~/.venvs/muse-core (created with
# `python3 -m venv ~/.venvs/muse-core`, then
# `pip install -e ~/Code/acp-python` for the official ACP Python SDK 0.8.1
# plus pydantic/pytest). Falls back to the system python with the cloned
# ACP SDK on PYTHONPATH.
set -eu
cd "$(dirname "$0")"
if [ -x "$HOME/.venvs/muse-core/bin/python" ]; then
    PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}" exec "$HOME/.venvs/muse-core/bin/python" -m muse_core "$@"
fi
if ! python3 -c "import acp" 2>/dev/null; then
    ACP_SRC="$HOME/Code/acp-python/src"
    if [ -d "$ACP_SRC" ]; then
        PYTHONPATH="$ACP_SRC${PYTHONPATH:+:$PYTHONPATH}"
        export PYTHONPATH
    else
        echo "muse-core: 'acp' package not found and $ACP_SRC missing." >&2
        echo "Install the ACP Python SDK: pip install -e ~/Code/acp-python" >&2
        exit 1
    fi
fi
PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m muse_core "$@"
