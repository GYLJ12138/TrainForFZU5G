@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "scripts\run_desktop_mes.py"
) else (
    start "" ".venv\Scripts\python.exe" "scripts\run_desktop_mes.py"
)
exit /b 0
