@echo off
rem Comic Workbench - opens the web interface (web_app.py). The classic PySide6 window starts from the classic launcher next to this one; both share projects, the shelf and settings.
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
rem Rebuild web\dist only when the front end changed since the last build: 0 ready, 1 build, 2 install first.
".venv\Scripts\python.exe" -X utf8 web_app.py --front-end-state
set "STATE=%errorlevel%"
if "%STATE%"=="0" goto open
where npm >nul 2>nul
if errorlevel 1 goto no_node
echo Building the web interface, this takes about half a minute...
set "BUILT=0"
pushd web
if "%STATE%"=="2" (
    call npm install --no-audit --no-fund || set "BUILT=1"
)
if "%BUILT%"=="0" (
    call npm run build || set "BUILT=1"
)
popd
if "%BUILT%"=="0" goto open
if exist "web\dist\index.html" (
    echo Could not rebuild the web interface. Press any key to open the last build.
    pause >nul
    goto open
)
echo Could not build the web interface.
pause
exit /b 1

:no_node
if exist "web\dist\index.html" (
    echo The web interface changed but Node.js is not installed, so the last build opens.
    goto open
)
echo The web interface has not been built yet. Install Node.js, then start again.
pause
exit /b 1

:open
start "" ".venv\Scripts\pythonw.exe" "web_app.py" %*
