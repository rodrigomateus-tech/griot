<#
.SYNOPSIS
Atalho PowerShell para iniciar o Griot sem duplicar lógica do CLI.

.EXAMPLE
.\griot.ps1
.\griot.ps1 --web
.\griot.ps1 --dir sandbox/teste-griot
#>
$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$pythonExe = if (Test-Path $venvPython) { $venvPython } else { "python" }

Push-Location $PSScriptRoot
try {
    & $pythonExe -m src.griot.cli @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
