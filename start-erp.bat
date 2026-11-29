@echo off
echo ========================================================
echo Starting Orbis ERP Containers...
echo ========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-erp.ps1"
pause
