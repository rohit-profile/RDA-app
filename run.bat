@echo off
cd /d "%~dp0"
py -m pip install -r requirements.txt || (echo Please install Python from python.org & pause & exit /b 1)
py app.py
pause
