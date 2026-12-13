@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Usage: Setup.cmd "D:\Games\World_of_Warships"
  exit /b 2
)
py -3.13 -B solver.py setup --game "%~1"
exit /b %errorlevel%
