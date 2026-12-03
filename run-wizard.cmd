@echo off
chcp 65001 >nul
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Yandex Station Update Wizard
cd /d "%~dp0"
echo Запускается мастер Яндекс Станций...
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-wizard.ps1"
if errorlevel 1 (
 echo.
 echo Запуск не завершён. Сообщение об ошибке показано выше.
 pause
)
