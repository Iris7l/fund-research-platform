@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Please install Python 3.10+ and add Python to PATH.
    pause
    exit /b 1
)
python launch_local.py
if errorlevel 1 (
    pause
    exit /b 1
)
