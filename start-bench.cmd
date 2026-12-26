@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B launch_studies.py --bench %*
if errorlevel 1 (
  echo RC Lab needs Python and ngspice. See docs/live-bench.md.
  pause
  exit /b 1
)
