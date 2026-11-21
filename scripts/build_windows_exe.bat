@echo off
title NMS Flora - Windows Standalone Executable Builder
cd /d "%~dp0\.."

echo ======================================================================
echo   NMS FLORA - Compiling Windows Standalone Executable (.exe)
echo ======================================================================
echo.

where pyinstaller >nul 2>nul
if %ERRORLEVEL% neq 0 (
    echo [!] PyInstaller is not currently installed.
    echo [*] Installing PyInstaller...
    pip install pyinstaller
    if %ERRORLEVEL% neq 0 (
        echo [ERROR] Failed to install PyInstaller. Please check internet connection.
        pause
        exit /b 1
    )
)

echo [*] Building nms-flora.exe using PyInstaller spec...
pyinstaller --clean -y nms-flora.spec

if %ERRORLEVEL% equ 0 (
    echo.
    echo ======================================================================
    echo [OK] Build Complete! Standalone Windows executable created at:
    echo      dist\nms-flora.exe
    echo ======================================================================
) else (
    echo [ERROR] PyInstaller compilation failed.
)

pause
