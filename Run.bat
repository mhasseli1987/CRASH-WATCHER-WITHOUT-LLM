@echo off
rem اجرای Crash Watcher (لوکال، بدون هوش مصنوعی)
setlocal
cd /d "%~dp0"
set "VENV=%~dp0..\.venv311"
if not exist "%VENV%\Scripts\pythonw.exe" (
    echo venv پیدا نشد: "%VENV%"
    pause
    exit /b 1
)
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0launch.py"
exit /b 0
