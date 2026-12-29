#!/bin/sh
# Run from a checkout or pipe the published script to sh. Never needs sudo.
set -eu

repo=https://github.com/ra1zzzengpt/alet.git
branch=master
bin=${ALET_BIN_DIR:-"$HOME/.local/bin"}
link=$bin/alet

fail() { printf 'alet: %s\n' "$*" >&2; exit 1; }

owns_link() {
    [ -L "$link" ] && [ "$(readlink -f -- "$link")" = "$root/alet" ]
}

check_link() {
    if [ -e "$link" ] || [ -L "$link" ]; then
        owns_link || fail "Already exists: $link. Choose a different ALET_BIN_DIR."
    fi
}

# Piped installs must never run a local install.sh from the caller's directory.
bootstrap() {
    command -v git >/dev/null 2>&1 || fail 'Install Git and try again.'
    root=${ALET_INSTALL_DIR:-"${XDG_DATA_HOME:-$HOME/.local/share}/alet"}
    case $root in /*) ;; *) fail 'ALET_INSTALL_DIR must be an absolute path.' ;; esac
    check_link
    export GIT_TERMINAL_PROMPT=0
    if [ -d "$root/.git" ]; then
        [ "$(git -C "$root" config --local --get remote.origin.url)" = "$repo" ] || fail "Unexpected repository at $root."
        [ "$(git -C "$root" branch --show-current)" = "$branch" ] || fail "Expected $branch at $root."
        git -C "$root" diff --quiet HEAD -- || fail "Local changes in $root. Update manually."
        printf 'Updating alet in %s\n' "$root"
        git -C "$root" pull --ff-only --no-rebase origin "$branch" </dev/null
    else
        mkdir -p -- "$(dirname -- "$root")"
        printf 'Installing alet in %s\n' "$root"
        git clone --single-branch --branch "$branch" -- "$repo" "$root" </dev/null
    fi
    # Use the local installer from the exact version we just checked out.
    exec sh "$root/install.sh" </dev/null
}

install_local() {
    root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
    if [ "${1:-}" = --uninstall ]; then
        owns_link || fail "This checkout does not own $link"
        unlink -- "$link"
        printf 'Removed %s. Sessions and checkout retained.\n' "$link"
        exit 0
    fi
    [ -f "$root/main.py" ] && [ -f "$root/requirements.txt" ] && [ -f "$root/alet" ] || fail 'Incomplete alet checkout.'
    check_link
    venv=$root/.venv
    py=$venv/bin/python
    if [ -e "$venv" ]; then
        [ -x "$py" ] && [ -f "$venv/pyvenv.cfg" ] || fail "Not a usable venv: $venv"
    fi
    if command -v uv >/dev/null 2>&1; then
        if [ ! -x "$py" ]; then uv venv --python '>=3.11' "$venv"; fi
        uv pip install --python "$py" -r "$root/requirements.txt"
    else
        python=${PYTHON:-python3}
        "$python" -c 'import sys; sys.exit(sys.version_info < (3,11))' 2>/dev/null || fail 'Install Python 3.11+ with venv and pip, or uv.'
        if [ ! -x "$py" ]; then "$python" -m venv "$venv" || fail 'Install python3-venv or uv and retry.'; fi
        "$py" -m pip install --disable-pip-version-check -r "$root/requirements.txt"
    fi
    "$py" -c 'import sys, tomllib, prompt_toolkit; sys.exit(sys.version_info < (3,11))' || fail 'Check Python version and dependencies.'
    chmod +x "$root/alet"
    "$root/alet" --help >/dev/null
    mkdir -p -- "$bin"
    if [ ! -L "$link" ]; then ln -s -- "$root/alet" "$link"; fi
    printf '\nalet installed → %s\n' "$link"
    case :$PATH: in
        *":$bin:"*) ;;
        *) printf 'Add %s to PATH, or run %s directly.\n' "$bin" "$link" ;;
    esac
    printf 'Try: alet --demo  |  In a project: alet  |  Resume: alet -c\n'
}

main() {
    case ${1:-} in
        -h|--help) printf 'Usage: [ALET_BIN_DIR=...] sh install.sh [--uninstall]\n'; return ;;
        ''|--uninstall) ;;
        *) fail 'Use sh install.sh [--uninstall]' ;;
    esac
    command -v bash >/dev/null 2>&1 || fail 'Install Bash and try again.'
    case ${0##*/} in
        sh|bash|dash|ash|ksh|-sh|-bash)
            [ "$#" -eq 0 ] || fail 'Run --uninstall from your installed checkout.'
            bootstrap ;;
        *) install_local "$@" ;;
    esac
}

main "$@"
