@echo off
cd /d "%~dp0"
where pythonw >nul 2>&1
if %errorlevel%==0 (
  start "" pythonw "%~dp0main_gui.py"
) else (
  python "%~dp0main_gui.py"
)
