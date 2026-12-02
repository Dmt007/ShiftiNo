@echo off
cd /d "%~dp0"
if not exist data mkdir data
if exist ShiftinoPanel.exe (
  start "Shiftino Data Control" ShiftinoPanel.exe
) else (
  python start_shiftino_panel.py
)
