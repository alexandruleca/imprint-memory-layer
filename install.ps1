# One-line installer for Imprint Memory Layer
#
# Usage:
#   irm https://raw.githubusercontent.com/alexandruleca/imprint-memory-layer/main/install.ps1 | iex
#
# Pin to a specific release (env var):
#   $env:IMPRINT_VERSION="v0.2.0"; irm .../install.ps1 | iex
#
# Latest dev build (a dev prerelease, or stable once it is newer):
#   $env:IMPRINT_CHANNEL="dev"; irm .../install.ps1 | iex
#
# Direct invocation supports args:
#   .\install.ps1 -Version v0.2.0
#   .\install.ps1 -Dev

param(
    [string]$Version = $env:IMPRINT_VERSION,
    [switch]$Dev,
    [switch]$Stable
)

$ErrorActionPreference = "Stop"

$Repo = "alexandruleca/imprint-memory-layer"
$InstallDir = Join-Path $env:USERPROFILE ".local\share\imprint"
$BinDir     = Join-Path $InstallDir "bin"

function Write-Info    { param($Msg) Write-Host "[*] $Msg" -ForegroundColor Cyan }
function Write-Success { param($Msg) Write-Host "[+] $Msg" -ForegroundColor Green }
function Write-Warn    { param($Msg) Write-Host "[!] $Msg" -ForegroundColor Yellow }
function Write-Fail    { param($Msg) Write-Host "[x] $Msg" -ForegroundColor Red; exit 1 }

# --- Resolve target tag ---
$Channel = $env:IMPRINT_CHANNEL
if ($Dev)    { $Channel = "dev" }
if ($Stable) { $Channel = "stable" }

# The dev channel's latest build is the highest release version, prerelease or
# stable: vX.Y.Z-dev.N precedes vX.Y.Z, and a stable release of a commit dev
# reached is not built again as a prerelease (ADR 0066).
function Select-LatestDev {
    param($Releases)
    $ranked = foreach ($release in $Releases) {
        if ($release.tag_name -match '^v(\d+)\.(\d+)\.(\d+)(?:-dev\.(\d+))?$') {
            [pscustomobject]@{
                Tag = $release.tag_name
                Major = [int]$Matches[1]; Minor = [int]$Matches[2]; Patch = [int]$Matches[3]
                Stable = -not $Matches[4]; Build = [int]$Matches[4]
            }
        }
    }
    ($ranked | Sort-Object Major, Minor, Patch, Stable, Build | Select-Object -Last 1).Tag
}

function Resolve-LatestDev {
    try {
        $releases = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases?per_page=30" -UseBasicParsing
    } catch {
        Write-Fail "Could not query GitHub API for dev release: $_"
    }
    return Select-LatestDev $releases
}

if ($Version) {
    $TargetTag = $Version
    Write-Info "Pinned release: $TargetTag"
} elseif ($Channel -eq "dev") {
    $TargetTag = Resolve-LatestDev
    if (-not $TargetTag) { Write-Fail "Could not resolve latest dev release from GitHub API" }
    Write-Info "Latest dev release: $TargetTag"
} else {
    $TargetTag = $null
    Write-Info "Channel: stable (latest)"
}

# Release archive URL
$ArchiveName = "imprint-windows-amd64.zip"
if ($TargetTag) {
    $ArchiveUrl = "https://github.com/$Repo/releases/download/$TargetTag/$ArchiveName"
} else {
    $ArchiveUrl = "https://github.com/$Repo/releases/latest/download/$ArchiveName"
}

# --- Check prerequisites ---
# Claude Code CLI is no longer required up-front: `imprint setup all` probes
# every supported host (Claude Code, Cursor, Codex, Copilot, Cline, OpenClaw,
# Claude/ChatGPT Desktop) and skips whichever aren't installed. Warn but
# don't bail — the user can install Claude Code later and run
# `imprint setup claude-code` to register on demand.
try {
    $null = Get-Command claude -ErrorAction Stop
} catch {
    Write-Warn "Claude Code CLI not found. Imprint will install and register with any other supported host; add Claude Code later from https://docs.anthropic.com/en/docs/claude-code/overview then run 'imprint setup claude-code'."
}

# --- Download and extract release archive ---
Write-Info "Downloading release archive: $ArchiveUrl"
$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("imprint-install-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $Tmp -Force | Out-Null
try {
    $Zip = Join-Path $Tmp $ArchiveName
    try {
        Invoke-WebRequest -Uri $ArchiveUrl -OutFile $Zip -UseBasicParsing
    } catch {
        Write-Fail "Download failed: $ArchiveUrl"
    }

    $ChecksumUrl = $ArchiveUrl.Substring(0, $ArchiveUrl.LastIndexOf('/')) + '/SHA256SUMS'
    $Checksums = (Invoke-WebRequest -Uri $ChecksumUrl -UseBasicParsing).Content
    $pattern = '^([0-9a-fA-F]{64})\s+\*?' + [regex]::Escape($ArchiveName) + '$'
    $matching = @($Checksums -split "`n" | Where-Object { $_.Trim() -match $pattern })
    if ($matching.Count -ne 1) { Write-Fail "Missing or duplicate checksum for $ArchiveName" }
    $expected = [regex]::Match($matching[0].Trim(), $pattern).Groups[1].Value.ToLowerInvariant()
    if ((Get-FileHash $Zip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { Write-Fail 'Archive checksum mismatch; nothing was installed' }

    Write-Info "Extracting to $InstallDir (preserving data\ and .venv\)..."
    Expand-Archive -Path $Zip -DestinationPath $Tmp -Force
    $Extracted = Join-Path $Tmp "imprint-windows-amd64"
    if (-not (Test-Path $Extracted)) { Write-Fail "Unexpected archive layout: $Extracted not found" }

    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    # Copy extracted tree over $InstallDir, skipping data\ and .venv\ so user state survives.
    Get-ChildItem -Path $Extracted -Force | ForEach-Object {
        if ($_.Name -in @("data", ".venv")) { return }
        Copy-Item -Path $_.FullName -Destination $InstallDir -Recurse -Force
    }

    $ImprintBin = Join-Path $InstallDir "bin\imprint.exe"
    if (-not (Test-Path $ImprintBin)) { Write-Fail "Binary missing after extract: $ImprintBin" }
    # The command is istaryo; imprint stays a permanent alias. Releases ship
    # bin\istaryo.exe as a copy of imprint.exe; copying it again also covers
    # an older pinned release, which has none, without leaving a newer one.
    $IstaryoBin = Join-Path $InstallDir "bin\istaryo.exe"
    Copy-Item -Path $ImprintBin -Destination $IstaryoBin -Force
} finally {
    Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
}

Write-Success "Binary ready at $ImprintBin"

# --- Add bin dir to user PATH (works in any shell, survives reboots) ---
$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ($UserPath -notlike "*$BinDir*") {
    [Environment]::SetEnvironmentVariable("Path", "$UserPath;$BinDir", "User")
    Write-Success "Added $BinDir to user PATH"
} else {
    Write-Info "$BinDir already in user PATH"
}
# Also inject into the current session so imprint works immediately.
if ($env:PATH -notlike "*$BinDir*") {
    $env:PATH = "$env:PATH;$BinDir"
}

# --- Run setup ---
Write-Info "Provisioning the managed Python runtime..."
& $ImprintBin bootstrap --non-interactive
if ($LASTEXITCODE -ne 0) { Write-Fail "imprint bootstrap failed (exit=$LASTEXITCODE)" }
Write-Info "Running imprint setup..."
& $ImprintBin setup --non-interactive
if ($LASTEXITCODE -ne 0) { Write-Fail "imprint setup failed (exit=$LASTEXITCODE)" }

Write-Success "Installation complete! 'istaryo' is available now, and 'imprint' runs it too (open a new terminal if the current one was already open)."
