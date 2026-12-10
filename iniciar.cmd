@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if %errorlevel% equ 0 (
    py -3 -B -m radar.web %*
) else (
    python -B -m radar.web %*
)
if errorlevel 1 pause
