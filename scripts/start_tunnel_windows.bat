@echo off
title NMS Flora - 24/7 Cloudflare Remote Tunnel
color 0B
cd /d "%~dp0\.."

echo ======================================================================
echo   NMS FLORA - Option 2: 24/7 Secure Cloudflare Remote Tunnel
echo   Access your Mandi Billing system from home over 4G/5G anytime!
echo ======================================================================
echo.

where cloudflared >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [!] cloudflared was not found on this Windows PC.
    echo.
    echo Please download cloudflared-windows-amd64.exe from:
    echo   https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
    echo.
    echo Rename it to cloudflared.exe and place it in this folder.
    echo.
    pause
    exit /b 1
)

echo [*] Starting Cloudflare secure tunnel to http://127.0.0.1:8080...
echo.
echo Look for the public HTTPS URL ending in .trycloudflare.com below:
echo ======================================================================
cloudflared.exe tunnel --url http://127.0.0.1:8080
pause
