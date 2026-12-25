#!/usr/bin/env bash
# Starts SpotOn on the phone. Runs inside Ubuntu; the `spoton` command in
# Termux (phone/spoton) calls it. See docs/decisions/2026-12-25.
#
#   run.sh            update from GitHub, then start on the real data
#   run.sh try        start the newest open pull request on a COPY of the data
#   run.sh try 25     same, for pull request #25
set -u

REPO="${SPOTON_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
STATE="${SPOTON_STATE:-$HOME/.spoton}"
PYTHON="${SPOTON_PYTHON:-python3}"

say() { printf '\n%s\n' "$*"; }
die() { say "$*"; exit 1; }

port_in_use() {
    "$PYTHON" - "$1" <<'PY'
import socket, sys
with socket.socket() as s:
    s.settimeout(1)
    sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
}

# Installs a requirements file into a venv, only when it changed since the
# last successful install.
ensure_libraries() {
    local venv="$1" requirements="$2" stamp="$1/.spoton-requirements"
    [ -x "$venv/bin/python" ] || "$PYTHON" -m venv "$venv" || return 1
    cmp -s "$requirements" "$stamp" && return 0
    say "Checking libraries (only needed when they change)..."
    "$venv/bin/python" -m pip install -q -r "$requirements" || return 1
    cp "$requirements" "$stamp"
}

# Always 127.0.0.1: reachable from this phone only, never from the Wi-Fi.
serve() {
    local code="$1" venv="$2" port="$3"
    say "SpotOn: http://localhost:$port   (stop with CTRL + C)"
    cd "$code" || exit 1
    exec "$venv/bin/python" -m streamlit run src/ui/review_app.py \
        --server.address 127.0.0.1 --server.port "$port" --server.headless true \
        --browser.gatherUsageStats false
}

update_main() {
    if [ "$(git -C "$REPO" branch --show-current)" != "main" ]; then
        say "Not on the main branch, so not updating."
    elif ! timeout 30 git -C "$REPO" fetch -q origin main; then
        say "Couldn't reach GitHub. Starting the version already here."
    elif ! git -C "$REPO" merge -q --ff-only FETCH_HEAD; then
        say "Couldn't update because of local changes. Starting the version already here."
    else
        say "Up to date: $(git -C "$REPO" log -1 --format=%s)"
    fi
}

start_main() {
    port_in_use 8501 && die "SpotOn is already running: http://localhost:8501"
    update_main
    ensure_libraries "$REPO/.venv" "$REPO/requirements.txt" \
        || say "Couldn't update the libraries. Trying with the ones already here."
    serve "$REPO" "$REPO/.venv" 8501
}

start_try() {
    local number="${1:-}" picked branch title
    port_in_use 8502 && die "A trial is already running: http://localhost:8502   (stop it first)"

    picked="$("$PYTHON" "$REPO/phone/pick_pull_request.py" "$number")" || exit 1
    IFS=$'\t' read -r number branch title <<<"$picked"
    say "Trying #$number: $title"

    timeout 60 git -C "$REPO" fetch -q origin "refs/heads/$branch" \
        || die "Couldn't download the change. Check your internet connection."

    # A separate checkout, so the installed version is never touched.
    local code="$STATE/try/code" data="$STATE/try/data" venv="$REPO/.venv"
    mkdir -p "$STATE/try"
    git -C "$REPO" worktree prune
    if [ -e "$code/.git" ]; then
        git -C "$code" checkout -q --force --detach FETCH_HEAD 2>/dev/null \
            || git -C "$code" checkout -q --force --detach "$(git -C "$REPO" rev-parse FETCH_HEAD)" \
            || die "Couldn't prepare the change."
    else
        git -C "$REPO" worktree add -q --force --detach "$code" FETCH_HEAD || die "Couldn't prepare the change."
    fi

    # A fresh copy of the data each time. If copying fails, stop: never fall
    # back to the real files.
    rm -rf "$data" && mkdir -p "$data/db" "$data/raw" "$data/archive" || die "Couldn't prepare the data copy."
    copy_data "$REPO/db" "$data/db"
    copy_data "$REPO/data/raw" "$data/raw"
    export SPOTON_DB_DIR="$data/db" SPOTON_RAW_DIR="$data/raw" SPOTON_ARCHIVE_DIR="$data/archive"

    # Different libraries go in their own venv, so a trial can't break the
    # installed one.
    if ! cmp -s "$code/requirements.txt" "$REPO/requirements.txt"; then
        venv="$STATE/try/venv"
    fi
    ensure_libraries "$venv" "$code/requirements.txt" || die "Couldn't install the libraries this change needs."

    say "This is a trial on a copy of your data. Nothing you do here is kept."
    serve "$code" "$venv" 8502
}

copy_data() {
    [ -d "$1" ] || return 0
    cp -a "$1/." "$2/" || die "Couldn't copy the data, so the trial was not started."
}

main() {
    case "${1:-}" in
        "") start_main ;;
        try) start_try "${2:-}" ;;
        *) die "Use: spoton, spoton try, or spoton try 25" ;;
    esac
}

# On one line with exit: an update may replace this file while it runs.
main "$@"; exit
