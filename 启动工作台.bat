@echo off
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if not errorlevel 1 (
    uv sync --frozen
    if errorlevel 1 (
        echo Could not prepare the desktop environment.
        pause
        exit /b 1
    )
)
if not exist ".venv\Scripts\pythonw.exe" (
    echo Install uv to prepare the desktop environment.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "app.py" %*
