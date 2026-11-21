' ==============================================================================
' NMS Flora - Create Windows Desktop Shortcut
' ==============================================================================
Set WshShell = CreateObject("WScript.Shell")
strDesktop = WshShell.SpecialFolders("Desktop")
strCurrentDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
strRootDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(strCurrentDir)

Set oShellLink = WshShell.CreateShortcut(strDesktop & "\NMS Flora.lnk")
oShellLink.TargetPath = strRootDir & "\start_windows.bat"
oShellLink.WorkingDirectory = strRootDir
oShellLink.Description = "NMS Flora - Flower Mandi Billing System"
oShellLink.WindowStyle = 1
oShellLink.IconLocation = strRootDir & "\src\web\static\favicon.ico, 0"
oShellLink.Save

WScript.Echo "NMS Flora Desktop Shortcut created successfully on your Desktop!"
