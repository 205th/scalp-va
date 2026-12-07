@echo off
cd /d "%~dp0"
if not exist "Launch Cartel.vbs" goto fail
start "" wscript.exe "%~dp0Launch Cartel.vbs"
exit /b
:fail
echo Extract ALL files from the ZIP first.
pause
