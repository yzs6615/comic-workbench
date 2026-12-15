@echo off
rem Comic Workbench - classic PySide6 window (app.py). The default launcher opens the web interface; both share projects, the shelf and settings.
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
