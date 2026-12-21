@echo off
cd /d "%~dp0"
if exist ShiftinoPanel.exe (
  start "Shiftino Data Control" "%~dp0ShiftinoPanel.exe"
) else (
  python start_shiftino_panel.py
)
