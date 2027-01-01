$ErrorActionPreference = 'Stop'
$folder = Split-Path -Parent $PSScriptRoot
$link = Join-Path $folder 'wuwa-score.lnk'
$launcher = Join-Path $folder 'start.cmd'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
if ((Test-Path -LiteralPath $link) -and $shortcut.TargetPath -ne $launcher) {
    Write-Warning 'Keeping the existing custom shortcut.'
    return
}
$shortcut.TargetPath = $launcher
$shortcut.WorkingDirectory = $folder
$shortcut.IconLocation = (Join-Path $folder 'wuwa_score\wuwa-score.ico') + ',0'
$shortcut.Description = 'wuwa-score'
$shortcut.Save()
