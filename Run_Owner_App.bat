@echo off
title NMS Flora - Owner Executive Console
color 0E
cd /d "%~dp0"

echo ======================================================================
echo   👑 NMS FLORA - OWNER EXECUTIVE CONSOLE
echo   Hosur Market  ^|  All-Device Executive Access (Win / Tab / Mobile)
echo ======================================================================
echo.
echo [1/3] Checking Python runtime...

where python >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set PY_CMD=python
    goto :PYTHON_FOUND
)

where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set PY_CMD=py
    goto :PYTHON_FOUND
)

echo [ERROR] Python 3 was not detected on this Windows PC!
echo Please install Python 3.8+ from https://www.python.org/
pause
exit /b 1

:PYTHON_FOUND
echo [OK] Using Python: %PY_CMD%
echo.
echo [2/3] Ensuring Mandi Billing Server is running on port 8080...
start "NMS Flora Server" /min %PY_CMD% src\web\app.py

timeout /t 2 /nobreak >nul

echo [3/3] Launching Owner Executive Console in app window...
where msedge >nul 2>nul
if %ERRORLEVEL% equ 0 (
    start msedge --app=http://localhost:8080/#owner
) else (
    start http://localhost:8080/#owner
)

echo.
echo ======================================================================
echo   👑 Owner Executive Console is live!
echo.
echo   Local PC Access:   http://localhost:8080/#owner
echo.
echo   Owner Mobile / Tablet Wi-Fi Access:
echo   Open the app on phone/tablet, and tap "👑 Owner Console" tab,
echo   or scan the on-screen QR Code under "All Devices".
echo ======================================================================
echo.
echo (Keep this window open or minimize it. Closing it will NOT stop the server.)
pause
