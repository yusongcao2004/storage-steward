#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec "${STORAGE_STEWARD_PYTHON:-$HOME/Documents/Codex/StorageStewardRuntime/venv/bin/python}" -m steward.launch config
