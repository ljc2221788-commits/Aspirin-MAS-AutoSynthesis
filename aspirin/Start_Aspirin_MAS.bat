@echo off
title Aspirin Automated Synthesis MAS - Cold Start Launcher
color 0A

:: Switch working directory to the folder where this .bat file is located
cd /d "%~dp0"

echo ============================================================================
echo   Automated Aspirin Synthesis Workflow via Multi-Agent System (MAS v11)
echo   First Prize - Hubei Provincial Chemistry Innovation Experiment Competition
echo ============================================================================
echo.

:: Step 1: Check Python environment
python --version >nul 2>&1
if %errorlevel% neq 0 (
    color 0C
    echo [ERROR] Python is not detected in your system PATH!
    echo Please install Python 3.9+ from https://www.python.org/ and check "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

for /f "tokens=*" %%i in ('python --version') do set PY_VER=%%i
echo [OK] Detected %PY_VER%
if not exist "logs" mkdir "logs"
echo [OK] Log directory ready: %~dp0logs
echo.

:MENU
echo Please select a launch mode:
echo   [1] Quick Demo / Sandbox Mode (perfect_pc_sandbox.py - No hardware required)
echo   [2] Launch MAS Backend + Core Synthesis Controller (MAS_v11.py + aspirin_v11.py)
echo   [3] Launch Core Synthesis Controller Only (aspirin_v11.py)
echo   [4] Launch Chinese Lightweight Entry (阿司匹林_v11.py)
echo   [0] Exit
echo.
set /p CHOICE="Enter option number (1-4 or 0): "

if "%CHOICE%"=="1" goto SANDBOX
if "%CHOICE%"=="2" goto FULL_MAS
if "%CHOICE%"=="3" goto CORE_ONLY
if "%CHOICE%"=="4" goto CN_ENTRY
if "%CHOICE%"=="0" exit /b 0

echo [WARN] Invalid option, please try again.
echo.
goto MENU

:SANDBOX
echo.
echo [INFO] Starting PC Sandbox Simulation Environment...
python perfect_pc_sandbox.py
pause
goto MENU

:FULL_MAS
echo.
echo [INFO] Starting MAS Multi-Agent Server in a separate window...
start "MAS_v11_Server" cmd /k "python MAS_v11.py"
timeout /t 2 /nobreak >nul
echo [INFO] Starting Core Synthesis Controller (aspirin_v11.py)...
python aspirin_v11.py
pause
goto MENU

:CORE_ONLY
echo.
echo [INFO] Starting Core Synthesis Controller (aspirin_v11.py)...
python aspirin_v11.py
pause
goto MENU

:CN_ENTRY
echo.
echo [INFO] Starting Chinese Lightweight MAS Entry...
python "阿司匹林_v11.py"
pause
goto MENU