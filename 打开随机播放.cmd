@echo off
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Set up the .venv folder and install requirements.txt as described in README.md.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0shuffle.py" %*
if errorlevel 1 (
  pause
  exit /b 1
)
