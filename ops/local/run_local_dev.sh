#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
FRONTEND_DIR="$PROJECT_ROOT/apps/frontend"
log() { echo "[fqp-dev] $(date '+%H:%M:%S')  $*"; }
fail() { echo "[fqp-dev] ERROR: $*" >&2; exit 1; }

command -v node >/dev/null 2>&1 || fail "Node.js is required."
command -v npm >/dev/null 2>&1 || fail "npm is required."

PYTHON_BIN="${FQP_PYTHON_BIN:-$PROJECT_ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
    if command -v python3.14 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3.14)"
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3)"
    else
        fail "Python 3.14 is required."
    fi
fi
PYTHON_VERSION="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 14) else 1)' \
    || fail "Python 3.14 is required; current runtime is $PYTHON_BIN ($PYTHON_VERSION)."

cd "$PROJECT_ROOT"
VITE="$FRONTEND_DIR/node_modules/.bin/vite"
[[ -x "$VITE" ]] || fail "Run npm --prefix apps/frontend ci first."
"$PYTHON_BIN" - <<'PYTHON'
import socket
for port in (5173, 8081):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
PYTHON

cleanup() {
    for pid in "${BACKEND_PID:-}" "${FRONTEND_PID:-}"; do
        if [[ -n "$pid" ]]; then
            kill -TERM "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
}
trap cleanup EXIT
trap 'exit 0' INT TERM

log "Source preview on http://127.0.0.1:5173/ with sandbox API on 8081"
env -i PATH="$PATH" HOME="$HOME" "$PYTHON_BIN" -m scripts.local.sandbox api dev &
BACKEND_PID=$!
(
    cd "$FRONTEND_DIR"
    exec env -i PATH="$PATH" HOME="$HOME" VITE_PROXY_TARGET=http://127.0.0.1:8081 "$VITE"
) &
FRONTEND_PID=$!
while kill -0 "$BACKEND_PID" 2>/dev/null && kill -0 "$FRONTEND_PID" 2>/dev/null; do
    sleep 1
done
fail "Preview process exited."
