@echo off
rem Start PortWarren on Windows without keeping a console window open.
cd /d "%~dp0"
uv sync --no-dev --quiet || (pause & exit /b 1)
start "" ".venv\Scripts\pythonw.exe" -m portwarren %*
