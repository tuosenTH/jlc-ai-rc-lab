@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --board %*
if errorlevel 1 pause
