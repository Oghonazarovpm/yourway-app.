@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto failed
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
echo Open http://127.0.0.1:8782 in your browser.
echo Keep this window open. Ctrl+C stops the demo.
".venv\Scripts\python.exe" server.py --demo --port 8782
if errorlevel 1 goto failed
exit /b
:failed
echo Startup failed. Read the error above.
pause
