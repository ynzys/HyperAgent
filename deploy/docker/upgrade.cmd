@echo off
cd /d "%~dp0" || exit /b 1
docker load -i image.tar || exit /b 1
call start.cmd
