@echo off
chcp 65001 >nul
title DeepAgent PLC Offline Deployment
echo ==============================================
echo   DeepAgent PLC - Offline Deployment
echo ==============================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy.ps1"
echo.
echo Done. Press any key to close...
pause >nul
