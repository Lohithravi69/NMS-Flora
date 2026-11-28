@echo off
title NMS Flora - Windows Auto-Start Background Server Setup
color 0A
cd /d "%~dp0\.."

echo ======================================================================
echo   NMS FLORA — Windows Auto-Start Background Server Setup
echo   Configuring Server to run AUTOMATICALLY on Windows boot (0 clicks)
echo ======================================================================
echo.

where python >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set PY_EXE=python
    goto :PYTHON_OK
)
where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set PY_EXE=py
    goto :PYTHON_OK
)

echo [ERROR] Python was not found in PATH!
echo Please install Python 3.8+ and ensure "Add python.exe to PATH" is checked.
pause
exit /b 1

:PYTHON_OK
set PROJECT_DIR=%CD%
set STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set VBS_TARGET=%STARTUP_DIR%\NMS_Flora_AutoServer.vbs

echo [*] Project Directory: %PROJECT_DIR%
echo [*] Windows Startup Folder: %STARTUP_DIR%
echo.

echo [1/3] Generating silent background launcher VBScript...
(
    echo ' NMS Flora Silent Background Server Auto-Start
    echo Set WshShell = CreateObject^("WScript.Shell"^)
    echo WshShell.CurrentDirectory = "%PROJECT_DIR%"
    echo ' Run server completely hidden (0 window mode)
    echo WshShell.Run "%PY_EXE% src\web\app.py", 0, False
    echo ' If cloud tunnel exists or cloudflared is present, start cloud tunnel silently too
    echo Set fso = CreateObject^("Scripting.FileSystemObject"^)
    echo If fso.FileExists^("%PROJECT_DIR%\cloudflared.exe"^) Or fso.FileExists^("%PROJECT_DIR%\scripts\start_cloud_tunnel.bat"^) Then
    echo     WshShell.Run "cmd /c scripts\start_cloud_tunnel.bat", 0, False
    echo End If
) > "%VBS_TARGET%"

if exist "%VBS_TARGET%" (
    echo [OK] Silent launcher installed to Startup folder:
    echo      %VBS_TARGET%
) else (
    echo [ERROR] Failed to write to Startup folder.
    pause
    exit /b 1
)

echo.
echo [2/3] Creating Windows Desktop App shortcuts...
cscript //nologo "%PROJECT_DIR%\scripts\create_windows_shortcut.vbs"
cscript //nologo "%PROJECT_DIR%\scripts\create_owner_shortcut.vbs"

echo.
echo [3/3] Starting Mandi Server in background now...
wscript "%VBS_TARGET%"

timeout /t 2 /nobreak >nul

echo.
echo ======================================================================
echo   SUCCESS! NMS Flora is now in AUTOMATIC RUNNING STATE!
echo ======================================================================
echo  1. The server will now start automatically whenever Windows boots.
echo  2. It runs silently in the background (no black terminal windows).
echo  3. All devices (Phones, Tablets, Laptops) can connect anytime.
echo  4. Desktop shortcuts created for Billing Counter and Owner Console.
echo ======================================================================
echo.
pause
