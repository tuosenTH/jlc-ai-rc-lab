@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --u5 %*
if errorlevel 1 (
  echo RC Lab needs Python and ngspice. See docs/scope-lab.md.
  pause
  exit /b 1
)
