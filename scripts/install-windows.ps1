# Great Sage local Windows installer (zero-cost, offline after pip install).
# Creates/reuses .venv, installs the editable package, bootstraps
# config/sage.yaml from the example without overwriting an existing file,
# installs Desktop voice launchers, and runs read-only diagnostics.
# Nothing is downloaded except Python packages selected by pip; no model
# weights are fetched unless -WarmupVoice is passed.

[CmdletBinding()]
param(
    [switch]$GpuVoice,
    [switch]$Dev,
    [switch]$WarmupVoice,
    [switch]$SkipShortcuts,
    [switch]$DryRun,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path (Join-Path $RepoRoot "pyproject.toml"))) {
    throw "Could not find pyproject.toml under $RepoRoot"
}
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$ConfigDir = Join-Path $RepoRoot "config"
$ConfigPath = Join-Path $ConfigDir "sage.yaml"
$ExamplePath = Join-Path $ConfigDir "sage.example.yaml"

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Invoke-Python([string[]]$Arguments) {
    & $VenvPython @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed (exit $LASTEXITCODE): greatsage $($Arguments -join ' ')"
    }
}

Write-Step "Checking Python 3.11+"
if ($DryRun) {
    Write-Host "DRY RUN: would verify $Python is Python 3.11 or newer"
} else {
    & $Python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 2)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.11+ is required. Install it from python.org (or 'winget install Python.Python.3.12') and re-run this installer."
    }
    Write-Host "Python OK"
}

Write-Step "Creating virtual environment (.venv)"
if ($DryRun) {
    Write-Host "DRY RUN: would create $VenvDir if missing"
} elseif (Test-Path $VenvPython) {
    & $VenvPython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 2)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Existing $VenvDir uses Python older than 3.11. Remove .venv and re-run the installer."
    }
    Write-Host "Reusing existing $VenvDir (Python 3.11+)"
} else {
    & $Python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
        throw "Could not create the virtual environment at $VenvDir"
    }
}

$extras = @()
if ($Dev) { $extras += "dev" }
if ($GpuVoice) { $extras += "voice-gpu" }
$installTarget = if ($extras.Count -gt 0) { ".[" + ($extras -join ",") + "]" } else { "." }

Write-Step "Installing Great Sage ($installTarget)"
if ($DryRun) {
    Write-Host "DRY RUN: would run `"$VenvPython`" -m pip install -e `"$installTarget`""
} else {
    Push-Location $RepoRoot
    try {
        & $VenvPython -m pip install --disable-pip-version-check -e $installTarget
        if ($LASTEXITCODE -ne 0) {
            throw "pip install failed (exit $LASTEXITCODE). Check your internet connection and Python version."
        }
    } finally {
        Pop-Location
    }
}

Write-Step "Preparing configuration"
if ($DryRun) {
    Write-Host "DRY RUN: would copy $ExamplePath to $ConfigPath only if it is missing"
} elseif (Test-Path $ConfigPath) {
    Write-Host "Keeping existing $ConfigPath (never overwritten)"
} elseif (Test-Path $ExamplePath) {
    Copy-Item -Path $ExamplePath -Destination $ConfigPath
    Write-Host "Created $ConfigPath from the example; edit paths or timezone if needed."
} else {
    Write-Warning "No example config found at $ExamplePath; built-in defaults will be used."
}

Write-Step "Validating configuration"
if ($DryRun) {
    Write-Host "DRY RUN: would run greatsage config validate --config `"$ConfigPath`""
} else {
    $validateArgs = @("-m", "greatsage", "config", "validate")
    if (Test-Path $ConfigPath) { $validateArgs += @("--config", $ConfigPath) }
    Invoke-Python $validateArgs
}

Write-Step "Installing Desktop launchers"
if ($SkipShortcuts) {
    Write-Host "Skipped (-SkipShortcuts)"
} elseif ($DryRun) {
    Write-Host "DRY RUN: would run greatsage voice shortcut and voice shortcut --act"
} else {
    $shortcutArgs = @("-m", "greatsage", "voice", "shortcut")
    if (Test-Path $ConfigPath) { $shortcutArgs += @("--config", $ConfigPath) }
    & $VenvPython @shortcutArgs
    if ($LASTEXITCODE -ne 0) { Write-Warning "Voice launcher was not installed." }
    & $VenvPython @($shortcutArgs + @("--act"))
    if ($LASTEXITCODE -ne 0) { Write-Warning "Action launcher was not installed." }
}

if ($WarmupVoice) {
    Write-Step "Warming up the STT model (caches files under models/whisper)"
    if ($DryRun) {
        Write-Host "DRY RUN: would run greatsage voice warmup"
    } else {
        $warmArgs = @("-m", "greatsage", "voice", "warmup")
        if (Test-Path $ConfigPath) { $warmArgs += @("--config", $ConfigPath) }
        & $VenvPython @warmArgs
        if ($LASTEXITCODE -ne 0) { Write-Warning "Voice warmup did not complete." }
    }
}

Write-Step "Running read-only diagnostics"
if ($DryRun) {
    Write-Host "DRY RUN: would run greatsage doctor --config `"$ConfigPath`""
} else {
    $doctorArgs = @("-m", "greatsage", "doctor")
    if (Test-Path $ConfigPath) { $doctorArgs += @("--config", $ConfigPath) }
    & $VenvPython @doctorArgs
    $doctorExit = $LASTEXITCODE
}

Write-Step "Done"
Write-Host "Repository: $RepoRoot"
Write-Host "Voice launchers: Desktop 'Great Sage Voice' and 'Great Sage Actions'"
Write-Host "Start the dashboard: `"$VenvPython`" -m greatsage serve"
Write-Host "Ollama is optional; NVIDIA NIM is configured in config/sage.yaml."
if (-not $DryRun -and $doctorExit -ne 0) {
    Write-Warning "Doctor reported failures; review the output above."
    exit 1
}
exit 0
