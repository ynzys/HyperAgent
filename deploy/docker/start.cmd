@echo off
setlocal
cd /d "%~dp0" || exit /b 1
docker compose config -q || goto failed
docker image inspect hyperagent-web:@VERSION@-@ARCH@ >nul 2>&1 || docker load -i image.tar || goto failed
docker compose up -d --no-build --pull never --wait --wait-timeout 150 || goto failed
echo HyperAgent is ready. Default URL http://localhost:8866
exit /b 0
:failed
echo Check Docker Desktop Linux containers and docker compose logs web.
pause
exit /b 1
