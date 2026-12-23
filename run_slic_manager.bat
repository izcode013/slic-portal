@echo off
rem SLIC Manager — one window for Portal + API services (replaces many terminals).
rem Does not change .env. Old launchers (run_portal_web.bat / run_portal_lan.bat) still work.
cd /d "%~dp0"
python tools\slic_manager.py
if errorlevel 1 pause
