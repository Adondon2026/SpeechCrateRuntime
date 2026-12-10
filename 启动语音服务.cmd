@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [SpeechCrate] Missing .venv. Run: py -3.12 -m venv .venv ^&^& .venv\Scripts\python.exe install.py
  pause
  exit /b 1
)
"%PY%" -X utf8 "%~dp0console_server.py" --with-core --open %*
set "CODE=%errorlevel%"
if not "%CODE%"=="0" (
  echo.
  echo [SpeechCrate] Exited with code %CODE%.
  pause
)
exit /b %CODE%
