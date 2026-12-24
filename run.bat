@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   SantaDraw - Secret Santa Organizer
echo   http://127.0.0.1:5000
echo.
python app.py
pause
