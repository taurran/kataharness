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
#                    It is used as it is and never brought up to date.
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
# Without --platform it installs for Claude Code and Codex, whichever this computer has
# (--platform all). With --json, --host-dir or --target-dir, or when the call installs
# nothing, the default is 'claude'.
# A ~/.kata-home that is there already is brought to KATA_REF first.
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
# An older home is brought to KATA_REF before anything is installed from it
#
# What cannot be brought up to date is not installed: installing an old version
# without a word is what this prevents.  Local changes and commits are never
# dropped.  The messages go to stderr, because --json owns stdout.
# --------------------------------------------------------------------------

# wants_newest <engine args>: fails for calls that install nothing (the list of find_install_root).
wants_newest() {
    for _arg in "$@"; do
        case "${_arg}" in
            --dry-run|--confirm|--uninstall|--install-hooks|--uninstall-hooks|-h|--help) return 1 ;;
        esac
    done
}

# choose_platform <engine args>: sets _default to the platform for a call that names none: every
# host that is here, when the call can mean that and the engine in _kata_home knows the word.
choose_platform() {
    _default=all
    if ! wants_newest "$@" || ! grep -q '_hosts_here' "${_kata_home}/tools/kata_install.py"; then
        _default=claude
    fi
    for _arg in "$@"; do
        case "${_arg}" in
            --platform|--platform=*) _default="" ;;
            --json|--host-dir|--host-dir=*|--target-dir|--target-dir=*) [ -z "${_default}" ] || _default=claude ;;
        esac
    done
}

# stop_refresh <reason> <what to do>
stop_refresh() {
    printf 'kata-install: error: %s\n' "$1" >&2
    printf 'Nothing was installed. %s\n' "$2" >&2
    printf 'To install the version that is there now, set KATA_SRC=%s\n' "${_kata_home}" >&2
    exit 1
}

home_git() {
    git -C "${_kata_home}" "$@"
}

refresh_home() {
    printf 'kata-install: bringing %s up to date (ref=%s) ...\n' "${_kata_home}" "${KATA_REF}" >&2
    if [ ! -d "${_kata_home}/.git" ] || ! home_git remote get-url origin > /dev/null; then
        stop_refresh "${_kata_home} is not a git clone with an origin, so it cannot be brought up to date." \
            "Rename that folder and run this again to get a new clone."
    fi
    # FETCH_HEAD is what origin just answered, so a stale remote-tracking ref (D157) has no say here.
    # stdin is closed, because in `curl | sh` it is this script.
    if ! home_git fetch --quiet origin "${KATA_REF}" < /dev/null \
        || ! _new=$(home_git rev-parse --verify --quiet 'FETCH_HEAD^{commit}') \
        || ! _old=$(home_git rev-parse --verify --quiet HEAD); then
        stop_refresh "${KATA_REF} could not be fetched from the origin of ${_kata_home}." "Look at the message of git above."
    fi
    # A home cloned from a tag fetches only that tag. update.sh needs the branch.
    if grep -q -F "branch '${KATA_REF}' of" "${_kata_home}/.git/FETCH_HEAD" \
        && ! home_git rev-parse --verify --quiet "refs/remotes/origin/${KATA_REF}" > /dev/null; then
        home_git remote set-branches --add origin "${KATA_REF}"
    fi
    if ! _dirty=$(home_git status --porcelain --untracked-files=no); then
        stop_refresh "git cannot say whether files in ${_kata_home} were changed." "Look at the message of git above."
    fi
    if [ "${_old}" = "${_new}" ]; then
        home_git update-ref refs/kata/installed "${_new}"
        printf 'kata-install: already up to date at %.12s%s\n' "${_new}" "${_dirty:+, with changed files of your own}" >&2
        return 0
    fi
    if [ -n "${_dirty}" ]; then
        printf '%s\n' "${_dirty}" >&2
        stop_refresh "files in ${_kata_home} were changed by hand (see above)." \
            "Set them aside with: git -C \"${_kata_home}\" stash    Then run this again."
    fi
    _own=0
    _branch=$(home_git symbolic-ref --quiet --short HEAD || :)
    if [ "${_branch}" = "${KATA_REF}" ]; then
        # The branch that is asked for moves forward, or not at all.
        home_git merge-base --is-ancestor HEAD "${_new}" || _own=1
    elif [ -z "${_branch}" ] && ! home_git merge-base --is-ancestor HEAD "${_new}" \
        && [ -z "$(home_git for-each-ref --contains HEAD --count=1)" ]; then
        _own=1  # no branch would keep them
    fi
    if [ "${_own}" = "1" ]; then
        stop_refresh "${_kata_home} holds commits that ${KATA_REF} does not have." \
            "Keep them on a branch of their own with: git -C \"${_kata_home}\" switch -c my-kata    Then run this again."
    fi
    # Otherwise the commit is checked out and every branch stays.
    if [ "${_branch}" = "${KATA_REF}" ]; then
        home_git merge --quiet --ff-only --no-overwrite-ignore "${_new}" >&2 || :
    else
        home_git -c advice.detachedHead=false checkout --quiet --no-overwrite-ignore --detach "${_new}" >&2 || :
    fi
    if [ "$(home_git rev-parse HEAD)" != "${_new}" ]; then
        stop_refresh "${_kata_home} could not be moved from $(printf '%.12s' "${_old}") to $(printf '%.12s' "${_new}")." \
            "Look at the message of git above."
    fi
    home_git update-ref refs/kata/installed "${_new}"  # so that a later pin knows this commit as Kata's
    printf 'kata-install: updated from %.12s to %.12s. Whatever links to this folder, such as skills of Claude Code, is new now too.\n' \
        "${_old}" "${_new}" >&2
}

# --------------------------------------------------------------------------
# Step 1 — resolve the harness home (priority order)
# --------------------------------------------------------------------------
if [ -n "${KATA_SRC:-}" ]; then
    # Offline / local-source override — use this path directly, no network.
    _kata_home="${KATA_SRC}"
elif [ -n "${KATA_HOME:-}" ] && [ -f "${KATA_HOME}/tools/kata_install.py" ]; then
    # KATA_HOME already contains a valid harness — idempotent, no re-clone.
    _kata_home="${KATA_HOME}"
    printf 'kata-install: KATA_HOME is set, so %s is used as it is and not brought up to date.\n' "${_kata_home}" >&2
elif [ -f "${_KATA_DEFAULT_HOME}/tools/kata_install.py" ]; then
    # Default home present — no second clone, but it may hold an older version.
    _kata_home="${_KATA_DEFAULT_HOME}"
    if wants_newest "$@"; then
        refresh_home
    fi
else
    # Clone to the default home.  The .git inside is legitimate repo metadata
    # (enables future `git pull` updates); it is not cruft.
    _kata_home="${_KATA_DEFAULT_HOME}"
    printf 'kata-install: cloning KataHarness (ref=%s) to %s ...\n' "${KATA_REF}" "${_kata_home}" >&2
    git clone --branch "${KATA_REF}" --depth 1 "${_KATA_REPO_URL}" "${_kata_home}"
    printf 'kata-install: clone complete.\n' >&2
fi

# The home that this script keeps gets its Python environment here, so that one command is enough.
# When that fails, the engine says what cannot be installed without it.
# uv would take the newest Python; tree-sitter has builds for 3.12 to 3.14 (tools/uv.lock).
if [ -z "${KATA_SRC:-}" ] && [ "${_kata_home}" = "${_KATA_DEFAULT_HOME}" ] && wants_newest "$@" \
    && [ -f "${_kata_home}/tools/uv.lock" ]; then
  if command -v uv > /dev/null 2>&1; then
    printf 'kata-install: preparing the Python environment of Kata (uv sync) ...\n' >&2
    UV_PYTHON="${UV_PYTHON:->=3.12,<3.15}" \
        uv sync --frozen --no-dev --inexact --quiet --project "${_kata_home}/tools" < /dev/null >&2 \
        || printf 'kata-install: warning: uv sync failed\n' >&2
  else
    printf 'kata-install: warning: uv is not installed. Codex and the command krun need it: https://docs.astral.sh/uv/\n' >&2
  fi
fi

# --------------------------------------------------------------------------
# Step 2 — sanity check
# --------------------------------------------------------------------------
if [ ! -f "${_kata_home}/tools/kata_install.py" ]; then
    printf 'kata-install: error: tools/kata_install.py not found in %s\n' "${_kata_home}" >&2
    exit 1
fi

# --------------------------------------------------------------------------
# Step 3 — without --platform: every host that is here, when the call can mean that
# --------------------------------------------------------------------------
choose_platform "$@"
if [ -n "${_default}" ]; then
    set -- --platform "${_default}" "$@"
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
        all|claude|codex) return 0 ;;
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
# An older version (KATA_REF) has no installed copy and does not know --set-source.
if grep -q -e '--set-source' tools/kata_install.py && find_install_root "$@"; then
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
