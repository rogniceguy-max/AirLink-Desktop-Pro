$WshShell = New-Object -comObject WScript.Shell
$Desktop = [System.Environment]::GetFolderPath('Desktop')
$Shortcut = $WshShell.CreateShortcut("$Desktop\AirLink Desktop Pro.lnk")
$CurrentDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonW = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $PythonW) { $PythonW = "pythonw.exe" }
$Shortcut.TargetPath = $PythonW
$Shortcut.Arguments = "main.py"
$Shortcut.WorkingDirectory = $CurrentDir
$Shortcut.IconLocation = "$CurrentDir\app_icon.ico, 0"
$Shortcut.Description = "AirLink Desktop Pro - 手机无线息屏协同与多窗口控制中心"
$Shortcut.Save()
Write-Host "已成功在桌面创建快捷方式: AirLink Desktop Pro"
