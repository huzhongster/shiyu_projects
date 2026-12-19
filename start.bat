@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   DeepAgent PLC - Docker Launcher
echo ============================================
echo.

where docker >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker not found.
    echo         Please install Docker Desktop first:
    echo         https://www.docker.com/products/docker-desktop/
    echo.
    pause
    exit /b 1
)

echo [1/2] Building and starting the container ...
docker compose up -d --build
if errorlevel 1 (
    echo.
    echo [ERROR] Failed to start. Please check the log above.
    pause
    exit /b 1
)

echo.
echo [2/2] Service started:
echo         Health : http://localhost:8000/health
echo         API docs: http://localhost:8000/docs
echo.
echo Useful commands:
echo         View logs: docker compose logs -f
echo         Stop     : docker compose down
echo.

start "" http://localhost:8000/docs
pause
endlocal
