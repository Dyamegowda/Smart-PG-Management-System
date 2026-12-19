@echo off
setlocal
cd /d "%~dp0"
if exist "%USERPROFILE%\Downloads\render.env" (
    call run.cmd --cloud "%USERPROFILE%\Downloads\render.env"
) else (
    call run.cmd --cloud
)
if errorlevel 1 pause
