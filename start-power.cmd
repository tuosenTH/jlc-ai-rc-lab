@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --power %*
if errorlevel 1 (
  echo RC Lab needs Python. See docs/power-lab.md.
  pause
  exit /b 1
)
