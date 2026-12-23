@echo off
rem Run as administrator to close the SLIC Portal LAN ports again.
setlocal EnableExtensions

net session >nul 2>&1
if errorlevel 1 (
  echo.
  echo This script must run as administrator.
  echo Right-click remove_lan_firewall.bat and choose "Run as administrator".
  echo.
  pause
  exit /b 1
)

echo.
echo Removing SLIC Portal LAN firewall rules...
netsh advfirewall firewall delete rule name="SLIC Portal 8000"
netsh advfirewall firewall delete rule name="SLIC Portal live 8080"
echo.
echo Done. Ports 8000 and 8080 are no longer opened for LAN by these rules.
echo.
pause
