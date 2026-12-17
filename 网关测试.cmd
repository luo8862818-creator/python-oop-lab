@echo off
setlocal
title Gateway Test - 29 cases
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Cannot find .venv\Scripts\python.exe
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 gateway\run.py --menu
if errorlevel 1 pause
