@echo off
setlocal
cd /d "%~dp0"
title VATOpportunity Agent
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto venv_ready
echo Creating the Python environment in .venv (first run only)...
py -3.12 -m venv .venv >nul 2>&1
if not exist "%PY%" py -3 -m venv .venv >nul 2>&1
if not exist "%PY%" python -m venv .venv >nul 2>&1
if not exist "%PY%" (
  echo.
  echo Python 3.12 or newer was not found. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH", then double-click this file again.
  pause
  exit /b 1
)
:venv_ready
fc /b requirements.txt ".venv\requirements.installed" >nul 2>&1
if not errorlevel 1 goto run
echo Installing the required packages (first run or after an update, a few minutes)...
"%PY%" -m pip --version >nul 2>&1 || "%PY%" -m ensurepip --upgrade >nul 2>&1
"%PY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing the packages failed. Check the internet connection and double-click this file again.
  pause
  exit /b 1
)
copy /y requirements.txt ".venv\requirements.installed" >nul
:run
"%PY%" run_local.py %*
if errorlevel 1 pause
