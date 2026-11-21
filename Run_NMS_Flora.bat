@echo off
title NMS Flora - Wholesale Mandi Billing
color 0A
cd /d "%~dp0"

echo ======================================================================
echo   NMS FLORA - Wholesale Flower Mandi Billing System
echo   Hosur Market  ^|  Multi-Device App (Windows / Tablet / Android)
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
echo.
echo Please install Python 3:
echo   1. Download Python from https://www.python.org/downloads/
echo   2. When installing, CHECK the box: "Add python.exe to PATH"
echo   3. Run this file (Run_NMS_Flora.bat) again.
echo.
pause
exit /b 1

:PYTHON_FOUND
echo [OK] Using Python: %PY_CMD%
echo.
echo [2/3] Starting Mandi Billing Server on port 8080...
start "NMS Flora Server" /min %PY_CMD% src\web\app.py

echo [3/3] Launching Web Application in browser...
timeout /t 2 /nobreak >nul

start http://localhost:8080

echo.
echo ======================================================================
echo   SUCCESS! NMS Flora is running.
echo.
echo   Local PC Access:  http://localhost:8080
echo.
echo   Tablets and Mobile Phones on the same Wi-Fi:
echo   Open the app in browser, tap "All Devices" in top bar
echo   or scan the on-screen QR Code with any phone/tablet camera!
echo ======================================================================
echo.
echo (Keep this window open or minimize it. Closing it will NOT stop the server.)
pause
