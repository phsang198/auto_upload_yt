@echo off
set "PROJECT_DIR=%~dp0"
set "ACTIVATE_SCRIPT=%PROJECT_DIR%.venv\Scripts\activate.bat"

if not exist "%ACTIVATE_SCRIPT%" (
    echo Cannot find virtual environment: "%PROJECT_DIR%.venv"
    pause
    exit /b 1
)

cd /d "%PROJECT_DIR%"
call "%ACTIVATE_SCRIPT%"
if errorlevel 1 (
    echo Failed to activate the virtual environment.
    pause
    exit /b 1
)

python -c "import sys; print('Python:', sys.executable)"
echo Type "python run.py" to start the uploader.
cmd /k
