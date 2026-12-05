@echo off
rem Double-click to start Job Search Assistant on Windows.
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (".venv\Scripts\python.exe" jobhunt.py %* & goto end)
where py >nul 2>nul && (py -3 jobhunt.py %* & goto end)
where python >nul 2>nul && (python jobhunt.py %* & goto end)
echo Python 3 is not installed. Get it from https://www.python.org/downloads/
echo During setup, tick "Add python.exe to PATH". Then double-click start.bat again.
:end
if "%~1"=="" pause
