@echo off
title NMS Flora - Cloud Tunnel Connector
color 0B
cd /d "%~dp0\.."

echo ======================================================================
echo   NMS FLORA — Cloud Tunnel Connector (Worldwide Secure HTTPS Access)
echo   Connects your Mandi Server to the Cloud so any phone/tablet anywhere
echo   can use NMS Flora with 0 router configuration or port-forwarding!
echo ======================================================================
echo.

if not exist "backups" mkdir backups
if not exist "local_data" mkdir local_data

set CLOUDFLARED_BIN=cloudflared
if exist "cloudflared.exe" set CLOUDFLARED_BIN="%CD%\cloudflared.exe"

where cloudflared >nul 2>nul
if %ERRORLEVEL% equ 0 goto :RUN_CLOUDFLARE
if exist "cloudflared.exe" goto :RUN_CLOUDFLARE

where ngrok >nul 2>nul
if %ERRORLEVEL% equ 0 (
    echo [*] Ngrok detected.
    echo [*] Starting secure HTTPS cloud tunnel to port 8080...
    ngrok http 8080
    goto :DONE
)

echo [!] Cloud tunnel tool (cloudflared or ngrok) is not installed.
echo.
echo To connect your Mandi Server PC to the cloud with a free HTTPS link:
echo   1. Download cloudflared: https://github.com/cloudflare/cloudflared/releases/latest
echo   2. Place cloudflared.exe in this project folder (%CD%).
echo   3. Run this script (start_cloud_tunnel.bat) again.
echo.
echo Alternatively, you can deploy NMS Flora directly to 24/7 cloud hosting
echo using the included cloud/Dockerfile or cloud/render.yaml!
echo.
pause
goto :DONE

:RUN_CLOUDFLARE
echo [*] Cloudflare Tunnel detected: %CLOUDFLARED_BIN%
echo [*] Starting secure HTTPS cloud tunnel to http://localhost:8080...
echo [*] Logging tunnel URL to backups\tunnel.log...
echo.
echo ----------------------------------------------------------------------
echo Copy the generated https://*.trycloudflare.com URL below into
echo your Android phone, tablet, or home laptop browser!
echo ----------------------------------------------------------------------
echo.
%CLOUDFLARED_BIN% tunnel --url http://localhost:8080 --logfile backups\tunnel.log
goto :DONE

:DONE
