@echo off
set "QQ_SHUFFLE_PYTHON=D:\CodexTools\python\Scripts\pythonw.exe"
if not exist "%QQ_SHUFFLE_PYTHON%" (
  echo Python environment unavailable: %QQ_SHUFFLE_PYTHON%
  pause
  exit /b 1
)
start "" "%QQ_SHUFFLE_PYTHON%" "%~dp0shuffle.py"
