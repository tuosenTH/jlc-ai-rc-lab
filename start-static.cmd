@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py %*
if errorlevel 1 (
  echo RC Lab requires 64-bit Python and KiCad ngspice. See README.md.
  pause
  exit /b 1
)
