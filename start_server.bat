@echo off
setlocal
chcp 65001 > nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else if exist "venv\Scripts\python.exe" (
    set "PY_CMD=venv\Scripts\python.exe"
) else (
    where py > nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py -3"
    ) else (
        where python > nul 2>&1
        if not errorlevel 1 (
            set "PY_CMD=python"
        )
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3 was not found. Activate your virtual environment or install Python 3.
    pause
    exit /b 1
)

echo Starting Literature Agent using: %PY_CMD%
echo Press Ctrl+C to stop the server.
%PY_CMD% agent_server.py
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Literature Agent exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
