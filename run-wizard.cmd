@echo off
chcp 65001 >nul
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Yandex Station Update Wizard
cd /d "%~dp0"
echo Запускается мастер обновления Яндекс Станций...
echo.
where py >nul 2>&1
if errorlevel 1 goto bundled
py -3 -c "import sys; sys.exit(sys.version_info.__lt__((3,11)))" >nul 2>&1
if errorlevel 1 goto bundled
py -3 bootstrap.py
goto finished
:bundled
if not exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" goto systempython
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" bootstrap.py
goto finished
:systempython
where python >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; sys.exit(sys.version_info.__lt__((3,11)))" >nul 2>&1
if errorlevel 1 goto missing
python bootstrap.py
goto finished
:missing
echo Требуется Python 3.11 или новее. Установите его с python.org.
goto end
:finished
if errorlevel 1 echo Ошибка запуска. Подробности показаны выше.
:end
echo.
pause
