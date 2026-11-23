@echo off
title NMS Flora - Remove Windows Auto-Start
color 0C
cd /d "%~dp0\.."

set STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set VBS_TARGET=%STARTUP_DIR%\NMS_Flora_AutoServer.vbs

echo ======================================================================
echo   NMS FLORA — Removing Windows Auto-Start
echo ======================================================================
echo.

if exist "%VBS_TARGET%" (
    del "%VBS_TARGET%"
    echo [OK] Removed auto-start script from Windows Startup.
) else (
    echo [INFO] No auto-start script found in Windows Startup.
)

echo.
echo Attempting to terminate any background Python server processes...
taskkill /F /FI "WINDOWTITLE eq NMS Flora Server*" >nul 2>nul

echo.
echo [OK] Windows Auto-Start removed.
pause
