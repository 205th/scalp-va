@echo off
rem Запасной запуск CARTEL ALGOS без VBS. Окно консоли остаётся открытым,
rem в нём видны ошибки. Основной запуск — "Launch Cartel.vbs".
chcp 65001 >nul
cd /d "%~dp0"
if not exist "bootstrap.py" goto noarchive
if not exist "scanner.py" goto noarchive

set "CHECK=import sys, tkinter; sys.exit(0 if sys.version_info >= (3,10) else 1)"
for %%P in ("py -3" "python" "python3") do (
    %%~P -c "%CHECK%" >nul 2>nul && (
        echo Запуск через: %%~P
        %%~P "%~dp0bootstrap.py"
        if errorlevel 1 pause
        exit /b
    )
)

echo.
echo Не найден Python 3.10+ с Tkinter.
echo Установите Python с https://www.python.org/downloads/windows/
echo и при установке отметьте "Add python.exe to PATH".
echo Список установленных версий: py -0p
echo.
pause
exit /b 1

:noarchive
echo Распакуйте ВСЕ файлы архива в одну папку и запускайте оттуда, а не из ZIP.
pause
exit /b 1