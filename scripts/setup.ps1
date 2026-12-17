# Prepara el entorno en Windows: crea .venv e instala la app en modo editable.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -e ".[dev]"
Write-Host "`nListo. Arranca con:  .\scripts\run.ps1 -Demo" -ForegroundColor Green
