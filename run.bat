@echo off
chcp 65001 >nul
title Noor - نور
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)

if not exist ".venv" (
  echo Preparing the environment for the first time...
  %PY% -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt

where tesseract >nul 2>nul
if %errorlevel% neq 0 (
  echo.
  echo [!] Tesseract is not installed - scanned books will not be readable.
  echo     Install it from: https://github.com/UB-Mannheim/tesseract/wiki
  echo     and tick "Arabic" during setup.
  echo.
)

set DATA_DIR=%cd%\data
echo.
echo   Noor is running on:  http://localhost:8080
echo   Close this window to stop it.
echo.
start "" http://localhost:8080
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
pause
