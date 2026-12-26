@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run install.bat first.
  pause
  exit /b
)
start "" ".venv\Scripts\pythonw.exe" -X utf8 beonyeok.py
