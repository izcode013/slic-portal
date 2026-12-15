@echo off
cd /d "%~dp0"
set SLIC_PORTAL=1
python -m streamlit run slic_portal_app.py --server.port 8502
