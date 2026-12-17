# Arranca ReverseCAN Studio. -Demo: carga el DBC de ejemplo y el simulador.
# -Sim: solo el simulador, sin DBC (como un coche desconocido).
param([switch]$Demo, [switch]$Sim)
Set-Location (Split-Path $PSScriptRoot -Parent)
$argsList = @("-m", "reversecan")
if ($Demo) { $argsList += "--demo" } elseif ($Sim) { $argsList += "--sim" }
& .\.venv\Scripts\pythonw.exe @argsList
