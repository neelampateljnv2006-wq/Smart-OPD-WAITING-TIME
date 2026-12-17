@echo off
REM Smart OPD - one-click start for Windows. Double-click this file.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3.10+ is required. Install it from python.org and tick "Add to PATH". & pause & exit /b 1)
if not exist .venv (
    echo Creating private Python environment...
    python -m venv .venv || (pause & exit /b 1)
)
call .venv\Scripts\activate.bat
python -m pip install -q -r requirements.txt || (echo Could not install requirements. Check your internet connection. & pause & exit /b 1)
python manage.py check >nul 2>nul
python app.py
pause

