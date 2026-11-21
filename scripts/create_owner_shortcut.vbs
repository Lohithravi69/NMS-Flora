' ==============================================================================
' NMS Flora - Create Windows Desktop Shortcut for Owner Executive Console
' ==============================================================================
Set WshShell = CreateObject("WScript.Shell")
strDesktop = WshShell.SpecialFolders("Desktop")
strCurrentDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
strRootDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(strCurrentDir)

Set oShellLink = WshShell.CreateShortcut(strDesktop & "\NMS Flora (Owner Console).lnk")
oShellLink.TargetPath = strRootDir & "\Run_Owner_App.bat"
oShellLink.WorkingDirectory = strRootDir
oShellLink.Description = "NMS Flora - Owner Executive Console"
oShellLink.WindowStyle = 1
oShellLink.IconLocation = strRootDir & "\src\web\static\favicon.ico, 0"
oShellLink.Save

WScript.Echo "NMS Flora Owner Console Shortcut created successfully on your Desktop!"
