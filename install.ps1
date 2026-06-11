param(
    [string]$InstallDir = (Join-Path $env:USERPROFILE 'wispr-ptbr'),
    [string]$Repo = 'Kempao/wispr-ptbr',
    [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Write-Step($Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Ensure-Parent($Path) {
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
}

if (-not $env:USERPROFILE) {
    throw 'USERPROFILE não encontrado. Rode este instalador no Windows PowerShell.'
}

$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ('wispr-ptbr-install-' + [Guid]::NewGuid().ToString('N'))
$zipPath = Join-Path $tempRoot 'WisprPTBR.zip'
$extractDir = Join-Path $tempRoot 'extract'

try {
    Write-Step "Consultando última release de $Repo"
    New-Item -ItemType Directory -Force -Path $tempRoot, $extractDir | Out-Null
    $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers @{ 'User-Agent' = 'wispr-ptbr-installer' }
    $asset = $release.assets | Where-Object { $_.name -eq 'WisprPTBR.zip' } | Select-Object -First 1
    if (-not $asset) {
        throw 'Release encontrada, mas asset WisprPTBR.zip não existe.'
    }

    Write-Step "Baixando $($asset.name)"
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zipPath -UseBasicParsing

    Write-Step "Extraindo em $InstallDir"
    if (-not (Test-Path $InstallDir)) {
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    }
    Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
    Copy-Item -Path (Join-Path $extractDir '*') -Destination $InstallDir -Recurse -Force

    Write-Step 'Removendo bloqueio do Windows nos arquivos baixados'
    Get-ChildItem -Path $InstallDir -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        try { Unblock-File -Path $_.FullName -ErrorAction SilentlyContinue } catch {}
    }

    $configExample = Join-Path $InstallDir 'config.example.json'
    $configPath = Join-Path $InstallDir 'config.json'
    if ((Test-Path $configExample) -and -not (Test-Path $configPath)) {
        Copy-Item $configExample $configPath
        Write-Step 'config.json criado a partir do config.example.json'
    }

    $correctionsSample = Join-Path $InstallDir 'corrections.sample.json'
    $correctionsPath = Join-Path $InstallDir 'corrections.json'
    if ((Test-Path $correctionsSample) -and -not (Test-Path $correctionsPath)) {
        Copy-Item $correctionsSample $correctionsPath
        Write-Step 'corrections.json criado a partir do corrections.sample.json'
    }

    $shortcutsScript = Join-Path $InstallDir 'create_shortcuts.ps1'
    if (Test-Path $shortcutsScript) {
        Write-Step 'Criando atalhos e inicialização automática'
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $shortcutsScript
    }

    $exe = Join-Path $InstallDir 'dist\WisprPTBR\WisprPTBR.exe'
    if (-not (Test-Path $exe)) {
        throw "Executável não encontrado em $exe"
    }

    Write-Step 'Instalação concluída'
    Write-Host "App: $exe"
    Write-Host 'Uso: segure Ctrl+Win, fale e solte para colar o texto.'

    if (-not $NoStart) {
        Write-Step 'Iniciando Wispr PT-BR'
        Start-Process -FilePath $exe -WorkingDirectory $InstallDir
    }
} finally {
    if (Test-Path $tempRoot) {
        Remove-Item -Recurse -Force $tempRoot -ErrorAction SilentlyContinue
    }
}
