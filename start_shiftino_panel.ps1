$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path data)) { New-Item -ItemType Directory data | Out-Null }
if (Test-Path .\ShiftinoPanel.exe) { Start-Process .\ShiftinoPanel.exe } else { Start-Process "http://127.0.0.1:8787"; python -m shiftino_platform --db data/shiftino.db serve --host 127.0.0.1 --port 8787 }
