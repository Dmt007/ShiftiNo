$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path data)) { New-Item -ItemType Directory data | Out-Null }
if (Test-Path .\ShiftinoPanel.exe) { Start-Process .\ShiftinoPanel.exe } else { python start_shiftino_panel.py }
