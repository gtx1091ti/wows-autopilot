@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
if not exist ".venv-runtime\Scripts\python.exe" (
  echo Run Setup.cmd first.
  exit /b 2
)
".venv-runtime\Scripts\python.exe" -B solver.py %*
exit /b %errorlevel%
