param(
    [string]$Version = 'dev'
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

$python = $env:WISPR_BUILD_PYTHON
if (-not $python) {
    $python = Join-Path $repoRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path $python)) {
    $python = 'python'
}

Write-Host '==> Running tests'
& $python -m pytest -q

Write-Host '==> Building PyInstaller bundle'
& $python -m PyInstaller .\WisprPTBR.spec --noconfirm

$exe = Join-Path $repoRoot 'dist\WisprPTBR\WisprPTBR.exe'
if (-not (Test-Path $exe)) {
    throw "Build failed: $exe not found"
}

Write-Host '==> Preparing release bundle'
$releaseDir = Join-Path $repoRoot 'release'
$staging = Join-Path $releaseDir 'bundle'
$zip = Join-Path $releaseDir 'WisprPTBR.zip'
Remove-Item -Recurse -Force $staging -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $staging | Out-Null

Copy-Item -Recurse -Force (Join-Path $repoRoot 'dist') $staging
Copy-Item -Force (Join-Path $repoRoot 'install.ps1') $staging
Copy-Item -Force (Join-Path $repoRoot 'create_shortcuts.ps1') $staging
Copy-Item -Force (Join-Path $repoRoot 'config.example.json') $staging
Copy-Item -Force (Join-Path $repoRoot 'corrections.sample.json') $staging
Copy-Item -Force (Join-Path $repoRoot 'README.md') $staging

Remove-Item -Force $zip -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $staging '*') -DestinationPath $zip -Force

Write-Host "==> Release bundle: $zip"
Write-Host "==> Version: $Version"
