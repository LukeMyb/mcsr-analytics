@echo off
setlocal

cd /d "%~dp0"

if not exist "config.toml" goto no_config
if not exist "frontend\dist\index.html" goto build_frontend
goto run_server

:no_config
echo [ERROR] config.toml not found.
echo Please copy config.example.toml to config.toml and edit your local paths.
pause
exit /b 1

:build_frontend
echo [INFO] Frontend build not found. Building frontend...
call npm run build --prefix frontend
if errorlevel 1 (
    echo [ERROR] Frontend build failed. Run "npm install --prefix frontend" first.
    pause
    exit /b 1
)

:run_server
echo [mcsr-analytics] Close the browser tab (or this window) to stop the server.
set "VENV_CLI=%~dp0.venv\Scripts\mcsr-analytics.exe"
if exist "%VENV_CLI%" (
    "%VENV_CLI%" serve --open --exit-on-close --bg-sync %*
) else (
    uv run mcsr-analytics serve --open --exit-on-close --bg-sync %*
)

set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [ERROR] Server exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
