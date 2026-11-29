#!/bin/bash

set -u

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
SYNC_SCRIPT="$ROOT_DIR/scripts/tsp_data_sync.py"

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/miniforge3/bin:$HOME/miniconda3/bin:$HOME/anaconda3/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

show_dialog() {
    local title="$1"
    local message="$2"
    local icon="$3"
    if command -v osascript >/dev/null 2>&1; then
        osascript - "$title" "$message" "$icon" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
    if (item 3 of argv) is "stop" then
        display dialog (item 2 of argv) with title (item 1 of argv) buttons {"OK"} default button "OK" with icon stop
    else
        display dialog (item 2 of argv) with title (item 1 of argv) buttons {"OK"} default button "OK" with icon note
    end if
end run
APPLESCRIPT
    fi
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

PYTHON_EXE="$(find_tsp_python || true)"
if [ -z "$PYTHON_EXE" ]; then
    message="Conda environment 'tsp' was not found."
    printf '%s\n' "$message" >&2
    show_dialog "TSP data sync failed" "$message" "stop"
    exit 1
fi

if [ ! -f "$SYNC_SCRIPT" ]; then
    message="User data sync helper is missing: $SYNC_SCRIPT"
    printf '%s\n' "$message" >&2
    show_dialog "TSP data sync failed" "$message" "stop"
    exit 1
fi

output="$("$PYTHON_EXE" "$SYNC_SCRIPT" push 2>&1)"
status=$?
printf '%s\n' "$output"

if [ "$status" -ne 0 ]; then
    show_dialog "TSP data sync failed" "${output:-Unknown sync error}" "stop"
    exit "$status"
fi

show_dialog "TSP data sync completed" "${output:-Portable user data is already up to date.}" "note"
exit 0
