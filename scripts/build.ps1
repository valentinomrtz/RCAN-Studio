# Genera la aplicación de Windows y su instalador.
#
#   .\scripts\build.ps1            -> dist\ReverseCAN Studio\ReverseCAN Studio.exe  +  dist\ReverseCAN-Studio-<versión>-Setup.exe
#   .\scripts\build.ps1 -NoInstaller   -> solo la carpeta con el .exe (portable)
#
# Requisitos: el entorno .venv (scripts\setup.ps1) e Inno Setup 6 para el instalador
# (winget install JRSoftware.InnoSetup). Las dependencias de empaquetado se instalan solas.
param([switch]$NoInstaller)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$py = ".\.venv\Scripts\python.exe"

Write-Host "1/4  Dependencias de empaquetado"
& $py -m pip install -q -e ".[build]"

$version = (& $py -c "import sys; sys.path.insert(0, 'src'); import reversecan; print(reversecan.__version__)").Trim()
Write-Host "     Versión $version"

Write-Host "2/4  Icono"
$env:QT_QPA_PLATFORM = "offscreen"
& $py packaging\make_icon.py
Remove-Item Env:QT_QPA_PLATFORM

Write-Host "3/4  Ejecutable (PyInstaller)"
& $py -m PyInstaller packaging\reversecan.spec --noconfirm --distpath dist --workpath build --log-level WARN
if ($LASTEXITCODE -ne 0) { throw "PyInstaller falló" }
$exe = "dist\ReverseCAN Studio\ReverseCAN Studio.exe"
$size = [math]::Round(((Get-ChildItem "dist\ReverseCAN Studio" -Recurse | Measure-Object Length -Sum).Sum / 1MB))
Write-Host "     $exe  ($size MB)"

if ($NoInstaller) { return }

Write-Host "4/4  Instalador (Inno Setup)"
$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Write-Warning "No se encontró Inno Setup 6. Instálalo con: winget install JRSoftware.InnoSetup"
    return
}
& $iscc /Q "/DAppVersion=$version" packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup falló" }
Get-Item "dist\ReverseCAN-Studio-$version-Setup.exe" | ForEach-Object {
    Write-Host ("     {0}  ({1} MB)" -f $_.FullName, [math]::Round($_.Length / 1MB))
}
