@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist "venv\Scripts\python.exe" (
    echo Missing venv. See backend\MYSQL.md for setup.
    exit /b 1
)
"venv\Scripts\python.exe" "backend\run.py" --init-db
exit /b %errorlevel%
