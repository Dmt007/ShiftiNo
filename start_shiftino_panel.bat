@echo off
cd /d "%~dp0"
if not exist data mkdir data
if exist ShiftinoPanel.exe (
  start "Shiftino Data Control" ShiftinoPanel.exe
) else (
  start "Shiftino Data Control" http://127.0.0.1:8787
  python -m shiftino_platform --db data\shiftino.db serve --host 127.0.0.1 --port 8787
)
