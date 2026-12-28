#!/usr/bin/env bash
# Install from a checkout or unpacked release. No sudo or shell startup edits.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
bin=${ALET_BIN_DIR:-"$HOME/.local/bin"}
link=$bin/alet
fail() { printf 'alet: %s\n' "$*" >&2; exit 1; }
case ${1:-} in
  --uninstall)
    [[ -L $link && $(readlink -f -- "$link") == "$root/alet" ]] || fail "This checkout does not own $link"
    unlink -- "$link"
    printf 'Removed %s. Sessions and checkout retained.\n' "$link"
    exit 0 ;;
  -h|--help) printf 'Usage: [ALET_BIN_DIR=...] bash install.sh [--uninstall]\n'; exit 0 ;;
  '') ;;
  *) fail 'Use bash install.sh [--uninstall]' ;;
esac
[[ -f $root/main.py && -f $root/requirements.txt && -f $root/alet ]] || fail 'Run install.sh from a complete alet checkout.'
if [[ -L $link || -e $link ]]; then
  [[ -L $link && $(readlink -f -- "$link") == "$root/alet" ]] || fail "Already exists: $link. Choose a different ALET_BIN_DIR."
fi
venv=$root/.venv
py=$venv/bin/python
[[ ! -e $venv || ( -x $py && -f $venv/pyvenv.cfg ) ]] || fail "Not a usable venv: $venv"
if command -v uv >/dev/null 2>&1; then
  if [[ ! -x $py ]]; then uv venv --python '>=3.11' "$venv"; fi
  uv pip install --python "$py" -r "$root/requirements.txt"
else
  python=${PYTHON:-python3}
  "$python" -c 'import sys; sys.exit(sys.version_info < (3,11))' 2>/dev/null || fail 'Install Python 3.11+ with venv and pip, or uv.'
  if [[ ! -x $py ]]; then "$python" -m venv "$venv" || fail 'Install python3-venv or uv and retry.'; fi
  "$py" -m pip install --disable-pip-version-check -r "$root/requirements.txt"
fi
"$py" -c 'import sys, tomllib, prompt_toolkit; sys.exit(sys.version_info < (3,11))' || fail 'Check Python version and dependencies.'
chmod +x "$root/alet"
"$root/alet" --help >/dev/null
mkdir -p -- "$bin"
if [[ ! -L $link ]]; then ln -s -- "$root/alet" "$link"; fi
printf '\nalet installed → %s\n' "$link"
case :$PATH: in
  *":$bin:"*) ;;
  *) printf 'For this shell: export PATH=%q:"$PATH"\n' "$bin" ;;
esac
printf 'Try: alet --demo  |  In a project: alet  |  Resume: alet -c\n'
