@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --dynamic %*
if errorlevel 1 (
  echo RC Lab requires Python, Node.js and ngspice. See docs/dynamic-validation-report.md.
  pause
  exit /b 1
)
