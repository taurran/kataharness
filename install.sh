#!/bin/sh
# install.sh — KataHarness one-command POSIX bootstrap
#
# QUICK START
#   curl -fsSL https://raw.githubusercontent.com/taurran/kataharness/master/install.sh | sh
#   # pass extra args via  sh -s --:
#   curl -fsSL .../install.sh | sh -s -- --platform codex
#   # Codex skills go to ~/.agents/skills, where Codex looks for them.
#
# ENVIRONMENT VARIABLES
#   KATA_HOME        reuse an existing harness home (skip the clone)
#   KATA_REF         git tag / branch / SHA to pin  (default: master)
#   KATA_SRC         local filesystem path to use as harness home — skips all
#                    network fetches (for offline smoke-testing or CI that
#                    already has a checkout):
#                      KATA_SRC=/path/to/KataHarness sh install.sh
#   KATA_PARENT_DIR  default parent project folder (forwarded to engine)
#   KATA_VAULT_DIR   vault location (forwarded to engine)
#
# SECURITY  — curl | sh tradeoff (plain statement, no overclaim)
#   The piped form executes bytes as they stream — nothing to hash first.
#   A checksum protects the download-THEN-run path (fetch the script to a
#   file, verify its SHA, then execute); it does NOT protect the piped form.
#   Mitigations shipped here:
#     • stable URL (raw.githubusercontent.com/taurran/kataharness/master/…)
#     • readable script
#     • KATA_REF env var for version-pinning to a specific tag or commit
#   Audit-friendly alternatives:
#     • git clone https://github.com/taurran/kataharness.git (inspect first)
#     • curl -fsSL .../install.sh -o install.sh && sh install.sh ...
#     • GitHub "Use this template" button (no remote script involved)
#   See docs/SETUP.md for the full tradeoff discussion.
#
# All arguments (after --) are forwarded unchanged to tools/kata_install.py.
# Defaults --platform to 'claude' when no --platform arg is supplied.
# For claude and codex the script adds --git-sha <commit> --set-source <folder>:
# the commit of the harness home, and its files, exported with git archive into the
# install root (--install-root, default ~/.kata-install) and removed afterwards.
# Uncommitted edits in the harness home are not part of what is copied there.

set -eu

# --------------------------------------------------------------------------
# Defaults
# --------------------------------------------------------------------------
_KATA_REPO_URL="https://github.com/taurran/kataharness.git"
_KATA_DEFAULT_HOME="${HOME}/.kata-home"
: "${KATA_REF:=master}"

# --------------------------------------------------------------------------
# Step 1 — resolve the harness home (priority order)
# --------------------------------------------------------------------------
if [ -n "${KATA_SRC:-}" ]; then
    # Offline / local-source override — use this path directly, no network.
    _kata_home="${KATA_SRC}"
elif [ -n "${KATA_HOME:-}" ] && [ -f "${KATA_HOME}/tools/kata_install.py" ]; then
    # KATA_HOME already contains a valid harness — idempotent, no re-clone.
    _kata_home="${KATA_HOME}"
elif [ -f "${_KATA_DEFAULT_HOME}/tools/kata_install.py" ]; then
    # Default home present — idempotent, no re-clone.
    _kata_home="${_KATA_DEFAULT_HOME}"
else
    # Clone to the default home.  The .git inside is legitimate repo metadata
    # (enables future `git pull` updates); it is not cruft.
    _kata_home="${_KATA_DEFAULT_HOME}"
    printf 'kata-install: cloning KataHarness (ref=%s) to %s ...\n' "${KATA_REF}" "${_kata_home}"
    git clone --branch "${KATA_REF}" --depth 1 "${_KATA_REPO_URL}" "${_kata_home}"
    printf 'kata-install: clone complete.\n'
fi

# --------------------------------------------------------------------------
# Step 2 — sanity check
# --------------------------------------------------------------------------
if [ ! -f "${_kata_home}/tools/kata_install.py" ]; then
    printf 'kata-install: error: tools/kata_install.py not found in %s\n' "${_kata_home}" >&2
    exit 1
fi

# --------------------------------------------------------------------------
# Step 3 — default --platform to 'claude' when not supplied
# --------------------------------------------------------------------------
_has_platform=0
for _arg in "$@"; do
    if [ "${_arg}" = "--platform" ]; then
        _has_platform=1
        break
    fi
done
if [ "${_has_platform}" = "0" ]; then
    set -- --platform claude "$@"
fi

# --------------------------------------------------------------------------
# Kata's installed copy of one commit (codex-host-parity DESIGN L30)
#
# Claude Code gets the krun command from it, Codex also the skills.  It is made
# from the files of a commit, never from this working folder, so uncommitted
# edits stay out.  Git runs here; the engine never starts it.
# --------------------------------------------------------------------------
_source=""
_status=0

# find_install_root <engine args>: sets _install_root when this call installs for
# Claude Code or Codex.  Fails for every other platform and verb.
find_install_root() {
    _install_root="${HOME}/.kata-install"
    _platform=""
    _previous=""
    for _arg in "$@"; do
        case "${_previous}" in
            --platform) _platform="${_arg}" ;;
            --install-root) _install_root="${_arg}" ;;
        esac
        case "${_arg}" in
            --platform=*) _platform="${_arg#*=}" ;;
            --install-root=*) _install_root="${_arg#*=}" ;;
            --dry-run|--confirm|--uninstall|--install-hooks|--uninstall-hooks|-h|--help) return 1 ;;
        esac
        _previous="${_arg}"
    done
    case "$(printf '%s' "${_platform}" | tr '[:upper:]' '[:lower:]')" in
        claude|codex) return 0 ;;
        *) return 1 ;;
    esac
}

# export_commit <commit>: puts its files into a new folder .source-* in the install
# root and sets _source.  Not in a temporary folder, because a sandboxed Codex worker
# can write there (AM-48).  Without it the engine says what cannot be installed.
export_commit() {
    if ! mkdir -p "${_install_root}" \
        || ! _source=$(mktemp -d "${_install_root}/.source-XXXXXX") \
        || ! git archive --format=tar --output="${_source}/.kata.tar" "$1" \
        || ! tar -xf "${_source}/.kata.tar" -C "${_source}"; then
        printf 'kata-install: warning: could not export commit %s to %s\n' "$1" "${_install_root}" >&2
        remove_source
        return 0
    fi
    rm -f "${_source}/.kata.tar"
}

remove_source() {
    if [ -n "${_source}" ]; then
        rm -rf "${_source}"
        _source=""
    fi
}
trap remove_source EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# run_engine <engine args>: starts the engine and leaves with its exit code.  Not with
# exec, because the exported files are removed afterwards.
run_engine() {
    if [ -n "${_source}" ]; then
        set -- --set-source "${_source}" "$@"
    fi
    if command -v uv > /dev/null 2>&1; then
        uv run python tools/kata_install.py "$@" || _status=$?
    elif command -v python3 > /dev/null 2>&1; then
        python3 tools/kata_install.py "$@" || _status=$?
    elif command -v python > /dev/null 2>&1; then
        python tools/kata_install.py "$@" || _status=$?
    else
        printf 'kata-install: error: Python not found.\n' >&2
        printf 'Install uv (https://docs.astral.sh/uv/) or Python 3.12+.\n' >&2
        _status=1
    fi
    exit "${_status}"
}

# --------------------------------------------------------------------------
# Steps 4–5 — export the commit → locate Python → invoke engine → propagate exit code
# All install logic lives in the engine; this script adds none of its own.
# --------------------------------------------------------------------------
cd "${_kata_home}"
if find_install_root "$@"; then
    _git_sha="unknown"
    # A .git of its own: a copy that lies inside another repository must not take that one's commit.
    if [ -e .git ] && _git_sha=$(git rev-parse --verify --quiet HEAD); then
        export_commit "${_git_sha}"
    else
        _git_sha="unknown"
        printf 'kata-install: warning: %s is not a Git checkout with a commit, so no copy of a commit can be installed.\n' \
            "${_kata_home}" >&2
    fi
    set -- --git-sha "${_git_sha}" "$@"
fi
run_engine "$@"
