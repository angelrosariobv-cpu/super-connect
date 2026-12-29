#Requires -Version 5.1
<#
.SYNOPSIS
    Build SuperConnect.exe with PyInstaller and create the desktop shortcut.

.DESCRIPTION
    Creates (or reuses) a Python 3.12 virtual environment in .venv, installs
    requirements-dev.txt, regenerates the icon, runs the test-suite, builds
    dist\SuperConnect.exe from super_connect.spec and creates the
    "Super Connect.lnk" shortcut on the current user's Desktop.

.PARAMETER SkipInstall
    Skip pip install (useful for offline rebuilds with an existing venv).

.PARAMETER SkipTests
    Skip pytest before packaging.

.PARAMETER SkipShortcut
    Do not create the desktop shortcut.
#>
[CmdletBinding()]
param(
    [switch]$SkipInstall,
    [switch]$SkipTests,
    [switch]$SkipShortcut
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $Root
$VenvDir = Join-Path $Root '.venv'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'

Write-Host '==> Super Connect build' -ForegroundColor Cyan
Write-Host "    Project: $Root"

if (-not (Test-Path $VenvPython)) {
    Write-Host '==> Creating .venv with Python 3.12 (required by winsdk wheels)' -ForegroundColor Cyan
    $py = Get-Command py -ErrorAction SilentlyContinue
    if (-not $py) {
        throw 'Python launcher (py.exe) was not found. Install Python 3.12 x64 and run this script again.'
    }
    & py -3.12 -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        throw 'Python 3.12 is required (winsdk 1.0.0b10 has no wheels for 3.13+). Install it from python.org and retry.'
    }
}

$pyVersion = & $VenvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($pyVersion -notin @('3.11', '3.12')) {
    throw ".venv uses Python $pyVersion; Super Connect needs Python 3.11 or 3.12 for winsdk."
}
Write-Host "    Python:  $pyVersion"

if (-not $SkipInstall) {
    Write-Host '==> Installing dependencies' -ForegroundColor Cyan
    & $VenvPython -m pip install --disable-pip-version-check --quiet --upgrade pip
    & $VenvPython -m pip install --disable-pip-version-check --quiet -r (Join-Path $Root 'requirements-dev.txt')
    if ($LASTEXITCODE -ne 0) { throw 'pip install failed.' }
}

Write-Host '==> Generating icon and UI assets' -ForegroundColor Cyan
& $VenvPython (Join-Path $Root 'scripts\generate_icons.py')
if ($LASTEXITCODE -ne 0) { throw 'Icon generation failed.' }

if (-not $SkipTests) {
    Write-Host '==> Running tests' -ForegroundColor Cyan
    & $VenvPython -m pytest
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed; build aborted.' }
}

Write-Host '==> Building dist\SuperConnect.exe' -ForegroundColor Cyan
& $VenvPython -m PyInstaller --noconfirm --clean (Join-Path $Root 'super_connect.spec')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

$exe = Join-Path $Root 'dist\SuperConnect.exe'
if (-not (Test-Path $exe)) { throw 'dist\SuperConnect.exe was not produced.' }
$sizeMb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "    Built: $exe ($sizeMb MB)" -ForegroundColor Green

if (-not $SkipShortcut) {
    & (Join-Path $PSScriptRoot 'create_shortcut.ps1')
}

Write-Host '==> Done.' -ForegroundColor Green
