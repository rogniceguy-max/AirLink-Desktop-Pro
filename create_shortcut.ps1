$WshShell = New-Object -comObject WScript.Shell
$Desktop = [System.Environment]::GetFolderPath('Desktop')
$Shortcut = $WshShell.CreateShortcut("$Desktop\AirLink Desktop Pro.lnk")
$Shortcut.TargetPath = "C:\Users\czy19\AppData\Local\Programs\Python\Python314\pythonw.exe"
$Shortcut.Arguments = "main.py"
$Shortcut.WorkingDirectory = "C:\Users\czy19\.gemini\antigravity\scratch\airlink-desktop"
$Shortcut.Description = "AirLink Desktop Pro - 手机无线息屏协同与多窗口控制中心"
$Shortcut.Save()
Write-Host "已成功在桌面创建快捷方式: AirLink Desktop Pro"
