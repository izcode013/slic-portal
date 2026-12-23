@echo off
rem Run once as administrator. Allows the SLIC Portal ports from the local network only,
rem and only on networks Windows marks as Private. Remove with remove_lan_firewall.bat.
rem Does NOT open 8510 (Python API) or 5173 (Vite).
setlocal EnableExtensions

net session >nul 2>&1
if errorlevel 1 (
  echo.
  echo This script must run as administrator.
  echo Right-click allow_lan_firewall.bat and choose "Run as administrator".
  echo.
  pause
  exit /b 1
)

echo.
echo Adding Windows Firewall rules for SLIC Portal LAN testing...
echo   - TCP 8000  ^(web^)   Private profile, local subnet only
echo   - TCP 8080  ^(live^)  Private profile, local subnet only
echo   - NOT opening 8510 or 5173
echo.

netsh advfirewall firewall delete rule name="SLIC Portal 8000" >nul 2>&1
netsh advfirewall firewall delete rule name="SLIC Portal live 8080" >nul 2>&1
netsh advfirewall firewall add rule name="SLIC Portal 8000" dir=in action=allow protocol=TCP localport=8000 profile=private remoteip=localsubnet
if errorlevel 1 (
  echo Failed to add the rule for port 8000.
  pause
  exit /b 1
)
netsh advfirewall firewall add rule name="SLIC Portal live 8080" dir=in action=allow protocol=TCP localport=8080 profile=private remoteip=localsubnet
if errorlevel 1 (
  echo Failed to add the rule for port 8080.
  pause
  exit /b 1
)

echo.
echo Done. Opened inbound TCP 8000 and 8080 for the local subnet on the Private
echo network profile only. Ports 8510 and 5173 were not opened.
echo Remove these rules later with remove_lan_firewall.bat ^(as administrator^).
echo.
pause
