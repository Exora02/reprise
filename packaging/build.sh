#!/usr/bin/env sh
# Builds a one-file Reprise app for the current system into dist/. Used by CI; works locally too.
# Builds in a throwaway environment with a uv-managed Python, which ships the shared library PyInstaller needs.
set -e
ENV_DIR="${TMPDIR:-/tmp}/reprise-build-env"
rm -rf "$ENV_DIR"
uv venv -q "$ENV_DIR" --python 3.13 --managed-python
uv pip install -q --python "$ENV_DIR" . pyinstaller
if [ -x "$ENV_DIR/Scripts/python.exe" ]; then PY="$ENV_DIR/Scripts/python.exe"; else PY="$ENV_DIR/bin/python"; fi
"$PY" -m PyInstaller packaging/reprise_app.py \
  --name reprise --onefile --console --noconfirm --clean \
  --collect-data reprise \
  --collect-all ytmusicapi \
  --collect-data anyascii \
  --collect-submodules uvicorn \
  --collect-submodules keyring \
  --copy-metadata keyring \
  --copy-metadata reprise-music
