@echo off
setlocal
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Project environment missing. Run: py -3 -m venv "%~dp0.venv" 1>&2
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0gufo_serve.py" %*
exit /b %errorlevel%
