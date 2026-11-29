#!/bin/bash

set -u

BACKEND_PORT=3018
FRONTEND_PORT=3011
STARTUP_TIMEOUT_SECONDS=90

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
ENV_FILE="$ROOT_DIR/.env"
LOG_DIR="$ROOT_DIR/data/logs"
SYNC_SCRIPT="$ROOT_DIR/scripts/tsp_data_sync.py"
BACKEND_URL="http://127.0.0.1:${BACKEND_PORT}/health"
FRONTEND_URL="http://127.0.0.1:${FRONTEND_PORT}/"

# Finder starts .command files with a minimal PATH. Include common Apple Silicon,
# Intel Homebrew, Conda, and Node locations without depending on shell profiles.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/miniforge3/bin:$HOME/miniconda3/bin:$HOME/anaconda3/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

show_error() {
    local message="$1"
    printf '\nTSP startup failed: %s\n' "$message" >&2
    if command -v osascript >/dev/null 2>&1; then
        osascript - "$message" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
    display dialog (item 1 of argv) with title "TSP startup failed" buttons {"OK"} default button "OK" with icon stop
end run
APPLESCRIPT
    fi
    exit 1
}

is_ready() {
    /usr/bin/curl --fail --silent --show-error --max-time 2 "$1" >/dev/null 2>&1
}

find_tsp_python() {
    local candidate=""
    local conda_base=""

    if [ "${CONDA_DEFAULT_ENV:-}" = "tsp" ] && [ -x "${CONDA_PREFIX:-}/bin/python" ]; then
        printf '%s\n' "$CONDA_PREFIX/bin/python"
        return 0
    fi

    if command -v conda >/dev/null 2>&1; then
        conda_base="$(conda info --base 2>/dev/null || true)"
        candidate="$conda_base/envs/tsp/bin/python"
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    fi

    for candidate in \
        "$HOME/miniforge3/envs/tsp/bin/python" \
        "$HOME/miniconda3/envs/tsp/bin/python" \
        "$HOME/anaconda3/envs/tsp/bin/python" \
        "/opt/homebrew/Caskroom/miniforge/base/envs/tsp/bin/python" \
        "/usr/local/Caskroom/miniforge/base/envs/tsp/bin/python"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    return 1
}

find_node() {
    local candidate=""
    local node_path=""

    if command -v node >/dev/null 2>&1; then
        node_path="$(command -v node)"
        if [ -x "$node_path" ]; then
            printf '%s\n' "$node_path"
            return 0
        fi
    fi

    for candidate in \
        /opt/homebrew/bin/node \
        /usr/local/bin/node \
        "$HOME"/.nvm/versions/node/*/bin/node \
        "$HOME"/.volta/bin/node; do
        if [ -x "$candidate" ]; then
            node_path="$candidate"
        fi
    done

    if [ -n "$node_path" ]; then
        printf '%s\n' "$node_path"
        return 0
    fi

    return 1
}

PYTHON_EXE="$(find_tsp_python || true)"
[ -n "$PYTHON_EXE" ] || show_error "Conda environment 'tsp' was not found."

NODE_EXE="$(find_node || true)"
[ -n "$NODE_EXE" ] || show_error "Node.js was not found. Install Node.js 20 or newer."

VITE_SCRIPT="$FRONTEND_DIR/node_modules/vite/bin/vite.js"
[ -f "$VITE_SCRIPT" ] || show_error "Frontend dependencies are missing. Run 'corepack pnpm install' in the frontend directory."

if [ ! -f "$ENV_FILE" ]; then
    [ -f "$ROOT_DIR/.env.example" ] || show_error "Neither .env nor .env.example exists."
    cp "$ROOT_DIR/.env.example" "$ENV_FILE" || show_error "Could not create .env from .env.example."
fi

mkdir -p "$LOG_DIR" || show_error "Could not create data/logs."

if ! is_ready "$BACKEND_URL" && ! is_ready "$FRONTEND_URL"; then
    [ -f "$SYNC_SCRIPT" ] || show_error "User data sync helper is missing: $SYNC_SCRIPT"
    "$PYTHON_EXE" "$SYNC_SCRIPT" pull || show_error "Could not safely synchronize portable user data."
fi

if ! is_ready "$BACKEND_URL"; then
    (
        cd "$BACKEND_DIR" || exit 1
        nohup "$PYTHON_EXE" -m uvicorn app.main:app \
            --env-file "$ENV_FILE" \
            --host 127.0.0.1 \
            --port "$BACKEND_PORT" \
            >>"$LOG_DIR/launcher-backend.out.log" \
            2>>"$LOG_DIR/launcher-backend.err.log" \
            </dev/null &
    ) || show_error "Could not start the backend."
fi

if ! is_ready "$FRONTEND_URL"; then
    (
        cd "$FRONTEND_DIR" || exit 1
        nohup env BACKEND_HOST=127.0.0.1 BACKEND_PORT="$BACKEND_PORT" \
            "$NODE_EXE" "$VITE_SCRIPT" \
            --host 127.0.0.1 \
            --port "$FRONTEND_PORT" \
            >>"$LOG_DIR/launcher-frontend.out.log" \
            2>>"$LOG_DIR/launcher-frontend.err.log" \
            </dev/null &
    ) || show_error "Could not start the frontend."
fi

elapsed=0
while [ "$elapsed" -lt "$STARTUP_TIMEOUT_SECONDS" ]; do
    if is_ready "$BACKEND_URL" && is_ready "$FRONTEND_URL"; then
        /usr/bin/open "$FRONTEND_URL"
        exit 0
    fi
    sleep 1
    elapsed=$((elapsed + 1))
done

show_error "TSP did not become ready within 90 seconds. Check data/logs/launcher-*.log for details."
