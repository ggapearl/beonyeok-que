@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY="
for %%V in (3.12 3.13 3.11 3.10) do if not defined PY py -%%V -c "import tkinter" >nul 2>nul && set "PY=py -%%V"
if not defined PY python -c "import sys,tkinter;sys.exit(not (3,10)<=sys.version_info[:2]<=(3,13))" >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% install.py
echo.
pause
exit /b
:nopython
echo.
echo Python 3.12 is not installed.
echo 1. Download the installer from the page that opens now.
echo 2. Tick "Add python.exe to PATH" and install.
echo 3. Run install.bat again.
start "" https://www.python.org/downloads/release/python-31210/
echo.
pause
