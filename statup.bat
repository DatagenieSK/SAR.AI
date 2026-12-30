@echo off
cd /d "%~dp0"

if not exist "venv\Scripts\activate.bat" (
    echo Virtual environment not found in "%~dp0venv".
    pause
    exit /b 1
)

call "venv\Scripts\activate.bat"

if "%HR_PASSWORD%"=="" (
    set /p "HR_PASSWORD=Enter local HR_PASSWORD: "
)

py app.py
pause
