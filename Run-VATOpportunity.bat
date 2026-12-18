@echo off
setlocal
cd /d "%~dp0"
title VATOpportunity Agent
if not exist run_local.py goto not_extracted
if not exist packages goto not_extracted
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONDONTWRITEBYTECODE="
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PY="
for %%V in (15 14 13 12) do (
  call :try "%LocalAppData%\Programs\Python\Python3%%V\python.exe"
  call :try "%LocalAppData%\Python\pythoncore-3.%%V-64\python.exe"
  call :try "%ProgramFiles%\Python3%%V\python.exe"
)
call :try python
for %%V in (3 3.15 3.14 3.13 3.12) do call :try py -%%V
if not defined PY goto no_python
%PY% run_local.py %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" pause
exit /b %CODE%

:try
if defined PY exit /b 0
%* run_local.py --can-run >nul 2>&1
if "%errorlevel%"=="0" set PY=%*
exit /b 0

:no_python
echo.
echo VATOpportunity Agent needs Python 3.12, 3.13, 3.14 or 3.15 (Windows 64-bit). Nothing else has to be installed.
echo Press any key to open the Python download page. After installing it, double-click this file again.
pause >nul
start "" https://www.python.org/downloads/
exit /b 1

:not_extracted
echo.
echo Some files of the app are missing. If you opened this file from inside the ZIP, right-click the ZIP,
echo choose "Extract All", then double-click Run-VATOpportunity.bat in the extracted folder.
pause
exit /b 1
