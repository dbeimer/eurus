#!/bin/sh
# La primera ejecución como en un Mac nuevo, sin tocar tu instalación: HOME vacío (sin ajustes ni
# perfil de shell), solo el PATH del sistema y una copia del agente sin .venv, .env ni overrides.
#   nada              sin livekit-server, uv ni Homebrew, y sin carpeta del agente
#   sin-herramientas  sin livekit-server, uv ni Homebrew; la copia del agente sí se encuentra
#   sin-config        con tus herramientas; copia del agente sin dependencias ni configuración
# Lo que se instale o configure queda en $BASE (los modelos de la copia enlazan a los tuyos).
set -e
case ${1:-} in nada|sin-herramientas|sin-config) ;; *) sed -n '2,7p' "$0"; exit 2 ;; esac
DESK=$(cd "$(dirname "$0")/.." && pwd)
AGENT=$(cd "$DESK/../agent" && pwd)
BASE="${TMPDIR:-/tmp}/eurus-first-run"
rm -rf "$BASE" && mkdir -p "$BASE/home" "$BASE/agent/storage"
touch "$BASE/home/.zshrc" # zsh asks a brand-new user to set it up otherwise
rsync -a --exclude .venv --exclude .env --exclude storage --exclude __pycache__ --exclude dist \
  --exclude .pytest_cache --exclude .ruff_cache "$AGENT/" "$BASE/agent/"
ln -s "$AGENT/storage/models" "$BASE/agent/storage/models"

SYSTEM=/usr/bin:/bin:/usr/sbin:/sbin
case $1 in
  nada) path=$SYSTEM agent= ;;
  sin-herramientas) path=$SYSTEM agent="$BASE/agent" ;;
  sin-config) path="$(dirname "$(command -v livekit-server)"):$(dirname "$(command -v uv)"):$SYSTEM" agent="$BASE/agent" ;;
esac

(cd "$DESK/src-tauri" && cargo build -q)
if ! nc -z localhost 1420 2>/dev/null; then
  (cd "$DESK" && pnpm -s dev >"$BASE/vite.log" 2>&1) & VITE=$!
  trap 'kill $VITE 2>/dev/null' EXIT
  until nc -z localhost 1420 2>/dev/null; do sleep 0.3; done
fi
# uv's cache and Pythons are yours, so `uv sync` does not download gigabytes again.
cache=$(uv cache dir 2>/dev/null || true) pythons=$(uv python dir 2>/dev/null || true)
echo "Prueba en $BASE ($1)"
env -i HOME="$BASE/home" USER="$USER" LOGNAME="$USER" SHELL=/bin/zsh TMPDIR="$TMPDIR" LANG="${LANG:-es_ES.UTF-8}" \
  PATH="$path" EURUS_DEV_AGENT="$agent" UV_CACHE_DIR="$cache" UV_PYTHON_INSTALL_DIR="$pythons" \
  "$DESK/src-tauri/target/debug/eurus-tauri"
