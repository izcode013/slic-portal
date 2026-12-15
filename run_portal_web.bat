@echo off
rem SLIC Portal (Laravel + React). Starts the web server, websockets (Reverb), queue,
rem fleet poller, Vite and the SLICBOT Python service together.
cd /d "%~dp0portal_web"
echo.
echo SLIC Portal:  http://127.0.0.1:8000
echo.
composer run dev
pause
