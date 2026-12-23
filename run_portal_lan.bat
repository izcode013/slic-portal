@echo off
rem SLIC Portal on the local network (for a colleague on the same LAN).
rem Does not change .env or run_portal_web.bat. Close the normal launcher window first
rem (it uses the same ports). Run allow_lan_firewall.bat once, as administrator.
setlocal EnableExtensions
cd /d "%~dp0portal_web"

echo.
echo === SLIC Portal — LAN test mode ===
echo.

rem --- Find this PC's LAN IPv4 address ---
set "LANIP="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -ne $null -and $_.NetAdapter.Status -eq 'Up' } | Select-Object -First 1).IPv4Address.IPAddress"`) do set "LANIP=%%i"
if "%LANIP%"=="" (
  echo Could not find this PC's network address. Check that you are connected, then try again.
  pause
  exit /b 1
)

echo   LAN address:  %LANIP%
echo   Give your colleague:  http://%LANIP%:8000
echo   ^(they must be on the same network; this PC must stay on^)
echo.

rem --- Warn if Windows marks the network as Public ---
set "NETPROFILE="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "$p = Get-NetConnectionProfile | Where-Object { $_.IPv4Connectivity -ne 'Disconnected' } | Select-Object -First 1; if ($p) { $p.NetworkCategory }"`) do set "NETPROFILE=%%i"
if /I "%NETPROFILE%"=="Public" (
  echo   WARNING: This PC's network profile is Public.
  echo   The firewall rules only allow Private networks, so colleagues may not connect.
  echo   Fix: Settings → Network → your Wi-Fi/Ethernet → set Network profile to Private.
  echo   Or run:  Set-NetConnectionProfile -NetworkCategory Private
  echo.
)

rem --- Check ports 8000, 8080, 8510 are free ---
set "PORTBUSY="
for %%P in (8000 8080 8510) do (
  for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %%P -State Listen -ErrorAction SilentlyContinue) { 'busy' }"`) do (
    echo   Port %%P is already in use. Close the other SLIC Portal window ^(or whatever is using it^), then try again.
    set "PORTBUSY=1"
  )
)
if defined PORTBUSY (
  echo.
  pause
  exit /b 1
)
echo   Ports 8000, 8080 and 8510 are free.
echo.

rem Per-session overrides (environment variables beat .env; .env is untouched).
rem APP_DEBUG=false and SLIC_LAN_MODE=1 hide the temporary Restart API button.
set "APP_URL=http://%LANIP%:8000"
set "APP_DEBUG=false"
set "SLIC_LAN_MODE=1"
set "SERVER_HOST=0.0.0.0"
set "REVERB_SERVER_HOST=0.0.0.0"
set "REVERB_HOST=%LANIP%"
set "REVERB_PORT=8080"
set "REVERB_SCHEME=http"
set "VITE_REVERB_HOST=%LANIP%"
set "VITE_REVERB_PORT=8080"
set "VITE_REVERB_SCHEME=http"

rem Prefer a fresh config read so session env overrides always win.
php artisan config:clear >nul 2>&1

rem The Vite dev server only works on this PC, so use built assets for the LAN.
if exist public\hot (
  echo   Removing public\hot so the portal serves built assets...
  del /f /q public\hot
)
echo Building the web assets ^(needed so colleagues load JS/CSS from this PC^)...
call npm run build
if errorlevel 1 (
  echo Build failed. See the messages above.
  pause
  exit /b 1
)
echo.

rem Child windows inherit the env vars above. Python API stays on 127.0.0.1 only.
start "SLIC reverb"  cmd /k php artisan reverb:start --host=0.0.0.0 --port=8080
start "SLIC watch"   cmd /k php artisan slic:watch
start "SLIC queue"   cmd /k php artisan queue:listen --tries=1 --timeout=340
rem /D sets the working directory (project root); API listens on loopback only.
start "SLIC api" /D "%~dp0" cmd /k python -m uvicorn slicbot_api:app --host 127.0.0.1 --port 8510

echo   Starting the web server on 0.0.0.0:8000 ...
echo   Colleague URL:  http://%LANIP%:8000
echo   Live updates use port 8080. The Python API stays on this PC only ^(127.0.0.1:8510^).
echo   Close this window to stop the web server; then close the other SLIC windows.
echo.

php artisan serve --host=0.0.0.0 --port=8000
pause
