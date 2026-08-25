Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
WshShell.Run "C:\Users\czy19\AppData\Local\Programs\Python\Python314\pythonw.exe main.py", 0, False
