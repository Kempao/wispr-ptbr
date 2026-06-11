$ErrorActionPreference = 'Stop'
$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $appDir 'dist\WisprPTBR\WisprPTBR.exe'
$icon = $exe
$desktop = [Environment]::GetFolderPath('Desktop')
$programsRoot = [Environment]::GetFolderPath('Programs')
$startup = [Environment]::GetFolderPath('Startup')
$programs = Join-Path $programsRoot 'Wispr PT-BR'
New-Item -ItemType Directory -Force -Path $programs | Out-Null
$shell = New-Object -ComObject WScript.Shell
function New-Shortcut($path, $target, $arguments, $description, $workingDir, $iconPath) {
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = $target
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $workingDir
    $shortcut.Description = $description
    $shortcut.IconLocation = $iconPath
    $shortcut.Save()
    Write-Host "Shortcut: $path"
}
function Remove-OldShortcut($path) {
    if (Test-Path $path) {
        Remove-Item -Force $path
        Write-Host "Removed old shortcut: $path"
    }
}
New-Shortcut (Join-Path $desktop 'Wispr PT-BR.lnk') $exe '' 'Inicia Wispr PT-BR em background' $appDir $icon
New-Shortcut (Join-Path $desktop 'Wispr PT-BR Painel.lnk') $exe '--app-gui' 'Abre painel principal Wispr PT-BR' $appDir $icon
New-Shortcut (Join-Path $desktop 'Wispr PT-BR Histórico.lnk') $exe '--history-gui' 'Abre histórico de transcrições Wispr PT-BR' $appDir $icon
New-Shortcut (Join-Path $desktop 'Wispr PT-BR Dicionário.lnk') $exe '--corrections-gui' 'Abre dicionário e correções Wispr PT-BR' $appDir $icon
Remove-OldShortcut (Join-Path $desktop 'Wispr PT-BR Correções.lnk')
Remove-OldShortcut (Join-Path $desktop 'Wispr PT-BR Status.lnk')
Remove-OldShortcut (Join-Path $desktop 'Wispr PT-BR Parar.lnk')
New-Shortcut (Join-Path $startup 'Wispr PT-BR.lnk') $exe '' 'Inicia Wispr PT-BR no login' $appDir $icon
New-Shortcut (Join-Path $programs 'Wispr PT-BR.lnk') $exe '' 'Inicia Wispr PT-BR em background' $appDir $icon
New-Shortcut (Join-Path $programs 'Painel.lnk') $exe '--app-gui' 'Abre painel principal Wispr PT-BR' $appDir $icon
New-Shortcut (Join-Path $programs 'Histórico.lnk') $exe '--history-gui' 'Abre histórico de transcrições Wispr PT-BR' $appDir $icon
New-Shortcut (Join-Path $programs 'Dicionário.lnk') $exe '--corrections-gui' 'Abre dicionário e correções Wispr PT-BR' $appDir $icon
Remove-OldShortcut (Join-Path $programs 'Correções.lnk')
Remove-OldShortcut (Join-Path $programs 'Status.lnk')
Remove-OldShortcut (Join-Path $programs 'Parar.lnk')
$oldStartupVbs = Join-Path $startup 'Wispr Whisper PT-BR.vbs'
if (Test-Path $oldStartupVbs) {
    Remove-Item -Force $oldStartupVbs
    Write-Host "Removed old startup VBS: $oldStartupVbs"
}
