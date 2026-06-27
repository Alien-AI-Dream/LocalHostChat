param (
    [string]$InstallDir = "$env:ProgramFiles\LocalHostChat"
)

$WshShell = New-Object -ComObject WScript.Shell

# Desktop shortcut
$Desktop = [Environment]::GetFolderPath("Desktop")
$Shortcut = $WshShell.CreateShortcut("$Desktop\LocalHostChat.lnk")
$Shortcut.TargetPath = "$InstallDir\LocalHostChat.exe"
$Shortcut.WorkingDirectory = $InstallDir
$Shortcut.Description = "局域网互传助手"
$Shortcut.Save()

# Start Menu shortcut
$StartMenu = [Environment]::GetFolderPath("Programs")
$StartMenuDir = "$StartMenu\LocalHostChat"
if (-not (Test-Path $StartMenuDir)) {
    New-Item -ItemType Directory -Path $StartMenuDir -Force | Out-Null
}
$Shortcut2 = $WshShell.CreateShortcut("$StartMenuDir\LocalHostChat.lnk")
$Shortcut2.TargetPath = "$InstallDir\LocalHostChat.exe"
$Shortcut2.WorkingDirectory = $InstallDir
$Shortcut2.Description = "局域网互传助手"
$Shortcut2.Save()

# Launch
Start-Process "$InstallDir\LocalHostChat.exe"
