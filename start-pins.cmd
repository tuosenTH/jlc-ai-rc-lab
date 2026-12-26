@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --pins %*
if errorlevel 1 pause
