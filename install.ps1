<#
.SYNOPSIS
    Installs Skyhand on Windows: Python environment, Whisper, and (optionally) Dexter.

.DESCRIPTION
    Run from the repo folder:
        powershell -ExecutionPolicy Bypass -File .\install.ps1
    Add -Dexter for the optional local Dexter-1 pointer model (NVIDIA GPU, ~6 GB download).

    Everything goes into %USERPROFILE%\.skyhand (or $env:SKYHAND_HOME). Nothing is
    installed system-wide except uv and Claude Code, and only after you agree.
#>
param(
    [switch]$Dexter,   # also install the Dexter-1 server (NVIDIA GPU)
    [switch]$NoLogin,  # skip the Claude login at the end
    [switch]$Yes       # answer yes to every question
)

$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot
$DexterRepo = 'https://github.com/Steelman-Labs/dexter'
$DexterCommit = '959f53a'

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    $text" -ForegroundColor Green }
function Ask($question) {
    if ($Yes) { return $true }
    $a = Read-Host "$question [Y/n]"
    return ($a -eq '' -or $a -match '^[yYjJ]')
}

# Same rule as skyhand/paths.py: keep using an older .freefall or .fritt-fall install if there is one.
if ($env:SKYHAND_HOME) { $Data = $env:SKYHAND_HOME }
elseif ($env:FREEFALL_HOME) { $Data = $env:FREEFALL_HOME }
else {
    $Data = Join-Path $env:USERPROFILE '.skyhand'
    if (-not (Test-Path "$Data\venv")) {
        foreach ($n in '.freefall', '.fritt-fall') {
            $Old = Join-Path $env:USERPROFILE $n
            if (Test-Path "$Old\venv") { $Data = $Old; break }
        }
    }
}
New-Item -ItemType Directory -Force $Data | Out-Null
$Venv = Join-Path $Data 'venv'
$Py = Join-Path $Venv 'Scripts\python.exe'

Write-Host "Skyhand installer" -ForegroundColor White
Write-Host "Data folder: $Data"

# ---- uv (fast Python installer; also fetches Python itself) ----
Step 'Checking for uv'
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    if (-not (Ask 'uv is not installed. Install it now from astral.sh?')) { throw 'uv is required.' }
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    $uv = Get-Command uv -ErrorAction Stop
}
Ok "uv: $($uv.Source)"

# ---- Python environment ----
Step 'Python 3.12 environment'
if (-not (Test-Path $Py)) { & uv venv --python 3.12 $Venv; if ($LASTEXITCODE) { throw 'uv venv failed' } }
Ok $Venv

Step 'Installing Skyhand dependencies (Whisper, CUDA libraries, ...)'
& uv pip install --python $Py -r (Join-Path $Repo 'requirements.txt')
if ($LASTEXITCODE) { throw 'Installing the requirements failed' }
Ok 'Done'

# ---- Claude Code ----
Step 'Checking for Claude Code'
$claude = Get-Command claude -ErrorAction SilentlyContinue
if (-not $claude -and -not (Test-Path "$env:USERPROFILE\.local\bin\claude.exe")) {
    if (Ask 'Claude Code is not installed. Install it now with the official installer?') {
        powershell -ExecutionPolicy ByPass -c "irm https://claude.ai/install.ps1 | iex"
    } else {
        Write-Host '    Skipped. Skyhand needs Claude Code (or --engine api with an API key).' -ForegroundColor Yellow
    }
}
else { Ok 'Found' }

# ---- Dexter (optional) ----
if ($Dexter) {
    Step "Dexter-1 server ($DexterRepo @ $DexterCommit)"
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'git is required for -Dexter' }
    $Dx = Join-Path $Data 'dexter'
    if (-not (Test-Path "$Dx\.git")) { & git clone $DexterRepo $Dx; if ($LASTEXITCODE) { throw 'git clone failed' } }
    & git -C $Dx -c advice.detachedHead=false checkout $DexterCommit
    if ($LASTEXITCODE) { throw 'git checkout failed' }

    $SVenv = Join-Path $Dx 'server\.venv'
    $SPy = Join-Path $SVenv 'Scripts\python.exe'
    if (-not (Test-Path $SPy)) { & uv venv --python 3.13 $SVenv; if ($LASTEXITCODE) { throw 'uv venv failed' } }
    Write-Host '    PyTorch with CUDA 12.8 (large download)...'
    & uv pip install --python $SPy torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128
    if ($LASTEXITCODE) { throw 'Installing PyTorch failed' }
    & uv pip install --python $SPy -e "$Dx\interfaces" -e "$Dx\server" triton-windows flash-linear-attention==0.6.1
    if ($LASTEXITCODE) { throw 'Installing the Dexter server failed' }
    & uv pip install --python $Py -e "$Dx\interfaces"
    if ($LASTEXITCODE) { throw 'Installing the Dexter client failed' }
    Ok 'Dexter is ready. The model (~1.7 GB) downloads the first time you start with --dexter.'
}

# ---- Log in ----
if (-not $NoLogin) {
    Step 'Claude login'
    Push-Location $Repo
    $status = & $Py -X utf8 -c "from skyhand.subscription import auth_status, find_claude, DEFAULT_CONFIG_DIR as d; import json; print(json.dumps(auth_status(find_claude(), d)))" 2>$null
    try {
        if ($status -match '"loggedIn": true') { Ok 'Already logged in' }
        else {
            Write-Host '    A browser opens. Pick the Claude account Skyhand should use.'
            & $Py -X utf8 -m skyhand --login
        }
    } finally { Pop-Location }
}

Write-Host "`nAll set. Start Skyhand with:" -ForegroundColor Green
Write-Host "    .\start.bat"
Write-Host "Say ""Hey Claude, ..."" or hold left Alt and talk. Swedish: .\start.bat --language sv"
