$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (Test-Path .\ShiftinoPanel.exe) { Start-Process (Join-Path $PSScriptRoot 'ShiftinoPanel.exe') } else { python start_shiftino_panel.py }
