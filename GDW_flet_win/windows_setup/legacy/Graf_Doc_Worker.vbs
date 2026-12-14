Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")

scriptFolder = fso.GetParentFolderName(WScript.ScriptFullName)

projectRoot = fso.GetParentFolderName(scriptFolder)
WshShell.CurrentDirectory = projectRoot

WshShell.Run "cmd /c uv run main.py", 0, False