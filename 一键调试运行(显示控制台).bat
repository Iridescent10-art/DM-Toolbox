@echo off
chcp 65001 >nul
cd /d "%~dp0"

if /i "%~1"=="--elevated" goto :launch
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList '/c','\"\"%~f0\" --elevated\"' -Verb RunAs"
    exit /b
)

:launch
where python >nul 2>nul
if %errorlevel% equ 0 (
    python -B launcher\main.py
) else (
    "C:\Users\17547\AppData\Local\Programs\Python\Python314\python.exe" -B launcher\main.py
)
pause