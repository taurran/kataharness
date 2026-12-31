<#
.SYNOPSIS
    KataHarness one-command Windows bootstrap.
.DESCRIPTION
    Resolves (or clones) the KataHarness home, then forwards all supplied
    arguments to tools/kata_install.py.  All install logic lives in the
    Python engine; this script is a thin wrapper.

    QUICK START
        irm https://raw.githubusercontent.com/taurran/kataharness/master/install.ps1 | iex
        # with args (download-then-run path — also checksum-verifiable):
        irm .../install.ps1 -OutFile install.ps1; .\install.ps1 --platform claude
        # Codex skills go to ~/.agents/skills, where Codex looks for them:
        .\install.ps1 --platform codex

    ENVIRONMENT VARIABLES
        KATA_HOME        reuse an existing harness home (skip the clone).
                         It is used as it is and never brought up to date.
        KATA_REF         git tag / branch / SHA to pin  (default: master)
        KATA_SRC         local filesystem path; skips all network fetches
                         (offline smoke-test: $env:KATA_SRC = 'C:\Dev\KataHarness')
        KATA_PARENT_DIR  default parent project folder (forwarded to engine)
        KATA_VAULT_DIR   vault location (forwarded to engine)

    SECURITY — irm | iex tradeoff (plain statement, no overclaim)
        The piped form executes bytes as they stream — nothing to hash first.
        A checksum protects the download-THEN-run path (fetch the script,
        verify its SHA, then execute); it does NOT protect the piped form.
        Mitigations shipped here:
          • stable URL (raw.githubusercontent.com/taurran/kataharness/master/…)
          • readable script
          • KATA_REF env var for version-pinning to a specific tag or commit
        Audit-friendly alternatives:
          • git clone https://github.com/taurran/kataharness.git  (inspect first)
          • irm .../install.ps1 -OutFile install.ps1; notepad install.ps1; .\install.ps1
          • GitHub 'Use this template' button  (no remote script at all)
        See docs/SETUP.md for the full tradeoff discussion.

    All positional/named arguments are forwarded to tools/kata_install.py.
    Without --platform it installs for Claude Code and Codex, whichever this computer has
    (--platform all). With --json, --host-dir or --target-dir, or when the call installs
    nothing, the default is 'claude'.
    A .kata-home that is there already is brought to KATA_REF first.
    For claude and codex the script adds --git-sha <commit> --set-source <folder>:
    the commit of the harness home, and its files, exported with git archive into the
    install root (--install-root, default ~/.kata-install) and removed afterwards.
    Uncommitted edits in the harness home are not part of what is copied there.
.NOTES
    Requires PowerShell 5.1+ (ships with Windows 10/11).
    Requires git for the clone path; uv or Python 3.12+ to run the engine.
#>

$ErrorActionPreference = 'Stop'

# --------------------------------------------------------------------------
# Defaults
# --------------------------------------------------------------------------
$_KataRepoUrl     = 'https://github.com/taurran/kataharness.git'
$_KataDefaultHome = Join-Path $env:USERPROFILE '.kata-home'
$_KataRef         = if ($env:KATA_REF) { $env:KATA_REF } else { 'master' }

# --------------------------------------------------------------------------
# An older home is brought to KATA_REF before anything is installed from it
# (same as in install.sh)
#
# What cannot be brought up to date is not installed: installing an old version
# without a word is what this prevents. Local changes and commits are never dropped.
# --------------------------------------------------------------------------

# False for calls that install nothing (the list of Get-KataInstallRoot).
function Test-KataWantsNewest {
    param([string[]]$EngineArgs)
    foreach ($_a in $EngineArgs) {
        if (@('--dry-run', '--confirm', '--uninstall', '--install-hooks', '--uninstall-hooks', '-h', '--help') -contains $_a) { return $false }
    }
    return $true
}

# Runs git and returns what it says, stderr too, as text. stderr must not end the
# script under Stop preference; the exit code decides.
function Invoke-KataGit {
    $_prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & git @args 2>&1 | ForEach-Object { "$_" }
    } finally {
        $ErrorActionPreference = $_prevEAP
    }
}

function Stop-KataRefresh {
    param([string]$KataHome, [string]$Reason, [string]$Advice)
    throw "kata-install: $Reason Nothing was installed. $Advice To install the version that is there now, set `$env:KATA_SRC = '$KataHome'"
}

function Update-KataHome {
    param([string]$KataHome, [string]$Ref)
    Write-Host "kata-install: bringing $KataHome up to date (ref=$Ref) ..."
    $_isClone = Test-Path (Join-Path $KataHome '.git') -PathType Container
    if ($_isClone) {
        $_said = @(Invoke-KataGit -C $KataHome remote get-url origin)
        $_isClone = $LASTEXITCODE -eq 0
        if (-not $_isClone) { $_said | ForEach-Object { Write-Host $_ } }
    }
    if (-not $_isClone) {
        Stop-KataRefresh $KataHome "$KataHome is not a git clone with an origin, so it cannot be brought up to date." 'Rename that folder and run this again to get a new clone.'
    }
    # FETCH_HEAD is what origin just answered, so a stale remote-tracking ref (D157) has no say here.
    Invoke-KataGit -C $KataHome fetch --quiet origin $Ref | ForEach-Object { Write-Host $_ }
    $_new = $_old = $null
    if ($LASTEXITCODE -eq 0) {
        $_new = Invoke-KataGit -C $KataHome rev-parse --verify --quiet 'FETCH_HEAD^{commit}' | Select-Object -Last 1
        $_old = Invoke-KataGit -C $KataHome rev-parse --verify --quiet HEAD | Select-Object -Last 1
    }
    if (-not $_new -or -not $_old) {
        Stop-KataRefresh $KataHome "$Ref could not be fetched from the origin of $KataHome." 'Look at the message of git above.'
    }
    $_from, $_to = $_old.Substring(0, 12), $_new.Substring(0, 12)
    if ($_old -eq $_new) {
        Write-Host "kata-install: already up to date at $_to"
        return
    }
    $_dirty = @(Invoke-KataGit -C $KataHome status --porcelain --untracked-files=no)
    if ($LASTEXITCODE -ne 0 -or $_dirty.Count -gt 0) {
        $_dirty | ForEach-Object { Write-Host $_ }
        Stop-KataRefresh $KataHome "files in $KataHome were changed by hand (see above)." "Commit them, or drop them with: & '$KataHome\update.ps1' --discard-local"
    }
    # On the branch that is asked for, it moves forward. Otherwise the commit is checked out and every branch stays.
    if ((Invoke-KataGit -C $KataHome symbolic-ref --quiet --short HEAD) -ceq $Ref) {
        Invoke-KataGit -C $KataHome merge --quiet --ff-only $_new | ForEach-Object { Write-Host $_ }
    } else {
        Invoke-KataGit -C $KataHome -c advice.detachedHead=false checkout --detach $_new | ForEach-Object { Write-Host $_ }
    }
    if ((Invoke-KataGit -C $KataHome rev-parse HEAD) -ne $_new) {
        Stop-KataRefresh $KataHome "$KataHome could not be moved from $_from to $_to." 'Look at the message of git above. The folder may hold commits of its own.'
    }
    Write-Host "kata-install: updated from $_from to $_to. Whatever links to this folder, such as skills of Claude Code, is new now too."
}

# --------------------------------------------------------------------------
# Step 1 — resolve the harness home (priority order)
# --------------------------------------------------------------------------
if ($env:KATA_SRC) {
    $_KataHome = $env:KATA_SRC
} elseif ($env:KATA_HOME -and (Test-Path (Join-Path $env:KATA_HOME 'tools\kata_install.py'))) {
    # KATA_HOME already contains a valid harness — idempotent, no re-clone.
    $_KataHome = $env:KATA_HOME
} elseif (Test-Path (Join-Path $_KataDefaultHome 'tools\kata_install.py')) {
    # Default home present — no second clone, but it may hold an older version.
    $_KataHome = $_KataDefaultHome
    if (Test-KataWantsNewest $args) { Update-KataHome $_KataHome $_KataRef }
} else {
    # Clone to the default home.  The .git inside is legitimate repo metadata.
    $_KataHome = $_KataDefaultHome
    Write-Host "kata-install: cloning KataHarness (ref=$_KataRef) to $_KataHome ..."
    # git clone ALWAYS writes "Cloning into ..." + progress to stderr, even on
    # success. PS 5.1 wraps native stderr in ErrorRecords when a caller merges
    # streams (`install.ps1 ... 2>&1`, CI/automation hosts), and Stop preference
    # turns the FIRST record into a TERMINATING error — aborting a successful
    # clone. Drop to 'Continue' for the one native call and print the merged
    # output; the $LASTEXITCODE gate below still owns failure (same class as
    # the update.ps1 fetch fix, 2026-07-21).
    $_prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & git clone --quiet --branch "$_KataRef" --depth 1 "$_KataRepoUrl" "$_KataHome" 2>&1 |
            ForEach-Object { Write-Host "$_" }
    } finally {
        $ErrorActionPreference = $_prevEAP
    }
    # PS 5.1 Stop preference does NOT trip on native nonzero exits; gate on
    # $LASTEXITCODE so a failed clone cannot fall through to false success.
    if ($LASTEXITCODE -ne 0) {
        throw "kata-install: git clone failed (exit $LASTEXITCODE; ref=$_KataRef, url=$_KataRepoUrl)"
    }
    Write-Host 'kata-install: clone complete.'
}

# The home that this script keeps gets its Python environment here, so that one command is enough.
# When that fails, the engine says what cannot be installed without it.
# uv would take the newest Python; tree-sitter has builds for 3.12 to 3.14 (tools/uv.lock).
if (-not $env:KATA_SRC -and $_KataHome -eq $_KataDefaultHome -and (Test-KataWantsNewest $args) -and
    (Test-Path (Join-Path $_KataHome 'tools\uv.lock')) -and (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'kata-install: preparing the Python environment of Kata (uv sync) ...'
    $_prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'  # as for the clone above: the exit code decides, not stderr
    $_UvPython = $env:UV_PYTHON
    try {
        if (-not $_UvPython) { $env:UV_PYTHON = '>=3.12,<3.15' }
        & uv sync --frozen --no-dev --inexact --quiet --project (Join-Path $_KataHome 'tools') 2>&1 | ForEach-Object { Write-Host "$_" }
        if ($LASTEXITCODE -ne 0) { Write-Host 'kata-install: warning: uv sync failed' }
    } finally {
        $env:UV_PYTHON = $_UvPython
        $ErrorActionPreference = $_prevEAP
    }
}

# --------------------------------------------------------------------------
# Step 2 — sanity check
# --------------------------------------------------------------------------
if (-not (Test-Path (Join-Path "$_KataHome" 'tools\kata_install.py'))) {
    # 'throw' (not 'exit'): piped via `irm | iex` this runs in the caller's
    # session, where 'exit' would terminate the host WINDOW. 'throw' surfaces
    # the error without closing it; as a file it still stops with a failure code.
    throw "kata-install: tools/kata_install.py not found in $_KataHome"
}

# --------------------------------------------------------------------------
# Step 3 — without --platform: every host that is here, when the call can mean that
# --------------------------------------------------------------------------
$_PassArgs = $args
if (-not @($args | Where-Object { $_ -eq '--platform' -or $_ -like '--platform=*' })) {
    $_Default = 'all'
    # An older engine (KATA_REF, KATA_HOME, KATA_SRC) does not know the word.
    if (-not (Test-KataWantsNewest $args) -or
        -not (Select-String -Quiet -SimpleMatch '_hosts_here' -LiteralPath (Join-Path $_KataHome 'tools\kata_install.py')) -or
        @($args | Where-Object { @('--json', '--host-dir', '--target-dir') -contains $_ -or $_ -like '--host-dir=*' -or $_ -like '--target-dir=*' })) {
        $_Default = 'claude'
    }
    $_PassArgs = @('--platform', $_Default) + $args
}

# --------------------------------------------------------------------------
# Kata's installed copy of one commit (codex-host-parity DESIGN L30; same as in
# the .sh scripts)
#
# Claude Code gets the krun command from it, Codex also the skills. It is made
# from the files of a commit, never from this working folder, so uncommitted
# edits stay out. Git runs here; the engine never starts it.
# --------------------------------------------------------------------------

# The install root when this call installs for Claude Code or Codex. Nothing for
# every other platform and verb.
function Get-KataInstallRoot {
    param([string[]]$EngineArgs)
    $_root = Join-Path $env:USERPROFILE '.kata-install'
    $_platform = ''
    $_previous = ''
    foreach ($_a in $EngineArgs) {
        if ($_previous -eq '--platform') { $_platform = $_a }
        elseif ($_previous -eq '--install-root') { $_root = $_a }
        if ($_a -like '--platform=*') { $_platform = $_a.Substring('--platform='.Length) }
        elseif ($_a -like '--install-root=*') { $_root = $_a.Substring('--install-root='.Length) }
        elseif (@('--dry-run', '--confirm', '--uninstall', '--install-hooks', '--uninstall-hooks', '-h', '--help') -contains $_a) { return }
        $_previous = $_a
    }
    if (@('all', 'claude', 'codex') -contains $_platform) { return $_root }
}

# Puts the files of a commit into a new folder .source-* in the install root and
# returns it. Not in a temporary folder, because a sandboxed Codex worker can write
# there (AM-48). Returns nothing when that fails; the engine then says what cannot
# be installed.
function Export-KataCommit {
    param([string]$Commit, [string]$InstallRoot)
    $_folder = $null
    $_prevEAP = $ErrorActionPreference
    try {
        $null = New-Item -ItemType Directory -Force -Path $InstallRoot
        $_new = Join-Path $InstallRoot ('.source-' + [guid]::NewGuid().ToString('N').Substring(0, 12))
        $null = New-Item -ItemType Directory -Path $_new
        $_folder = (Resolve-Path -LiteralPath $_new).ProviderPath
        $_zip = Join-Path $_folder '.kata.zip'
        # stderr must not end the script under Stop preference; the exit code decides.
        $ErrorActionPreference = 'Continue'
        & git archive --format=zip "--output=$_zip" $Commit 2>&1 | ForEach-Object { Write-Host "$_" }
        $_code = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($_code -ne 0) { throw "git archive failed (exit $_code)" }
        Expand-Archive -LiteralPath $_zip -DestinationPath $_folder
        Remove-Item -LiteralPath $_zip -Force
        return $_folder
    } catch {
        Write-Host "kata-install: warning: could not export commit $Commit to ${InstallRoot}: $_"
        Remove-KataSource $_folder
    } finally {
        $ErrorActionPreference = $_prevEAP
    }
}

function Remove-KataSource {
    param([string]$Folder)
    if ($Folder) { Remove-Item -LiteralPath $Folder -Recurse -Force -ErrorAction SilentlyContinue }
}

# --------------------------------------------------------------------------
# Steps 4–5 — export the commit → locate Python → invoke engine → propagate exit code
# All install logic lives in the engine; this script adds none of its own.
# --------------------------------------------------------------------------
$_OrigLocation = Get-Location
$_Source = $null
Set-Location "$_KataHome"
try {
    $_InstallRoot = Get-KataInstallRoot $_PassArgs
    if ($_InstallRoot) {
        $_GitSha = $null
        # A .git of its own: a copy that lies inside another repository must not take that one's commit.
        if ((Test-Path '.git') -and (Get-Command git -ErrorAction SilentlyContinue)) {
            $_prevEAP = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'  # as for the clone above: the exit code decides, not stderr
            $_GitSha = (& git rev-parse --verify --quiet HEAD 2>$null)
            if ($LASTEXITCODE -ne 0) { $_GitSha = $null }
            $ErrorActionPreference = $_prevEAP
        }
        if ($_GitSha) {
            $_Source = Export-KataCommit $_GitSha $_InstallRoot
        } else {
            $_GitSha = 'unknown'
            Write-Host "kata-install: warning: $_KataHome is not a Git checkout with a commit, so no copy of a commit can be installed."
        }
        $_PassArgs = @('--git-sha', $_GitSha) + $_PassArgs
        if ($_Source) { $_PassArgs = @('--set-source', $_Source) + $_PassArgs }
    }

    # The engine + uv write informational stderr on SUCCESS (the engine's
    # vault-recommendation note prints to stderr by design on a fresh install;
    # uv prints sync progress) — the same merged-stream termination hazard as
    # the clone above. EAP drops for the one invocation; the exit-code gate
    # below still owns failure.
    $_prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            & uv run python tools/kata_install.py @_PassArgs 2>&1 | ForEach-Object { "$_" }
        } elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
            & python3 tools/kata_install.py @_PassArgs 2>&1 | ForEach-Object { "$_" }
        } elseif (Get-Command python -ErrorAction SilentlyContinue) {
            & python tools/kata_install.py @_PassArgs 2>&1 | ForEach-Object { "$_" }
        } else {
            throw 'kata-install: Python not found. Install uv (https://docs.astral.sh/uv/) or Python 3.12+.'
        }
    } finally {
        $ErrorActionPreference = $_prevEAP
    }
    $_ExitCode = $LASTEXITCODE
} finally {
    Remove-KataSource $_Source
    Set-Location "$_OrigLocation"
}

# Propagate the engine's exit code WITHOUT 'exit' — under `irm | iex` this script
# runs in the caller's session, so a bare 'exit' (even 'exit 0') closes the host
# WINDOW. Set $LASTEXITCODE for the download-then-run path; 'throw' only on a real
# failure (surfaces in red, window stays open). Success simply falls off the end.
$global:LASTEXITCODE = $_ExitCode
if ($_ExitCode -ne 0) {
    throw "kata-install: engine exited with code $_ExitCode"
}
