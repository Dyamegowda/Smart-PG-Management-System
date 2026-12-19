@echo off
setlocal
cd /d "%~dp0"
set "PGPY=.venv\Scripts\python.exe"
if not exist "%PGPY%" if exist "..\Smart_PG_Manager\Smart_PG_Manager\.venv\Scripts\python.exe" set "PGPY=..\Smart_PG_Manager\Smart_PG_Manager\.venv\Scripts\python.exe"
if not exist "%PGPY%" (
    python -m venv .venv
    if errorlevel 1 exit /b 1
)
"%PGPY%" -c "import flask, flask_login, mysql.connector, pymongo, gridfs, reportlab, qrcode, PIL" 2>nul
if errorlevel 1 (
    "%PGPY%" -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
)
"%PGPY%" start_pg.py %*

