<#
  Release completo: motor → app → firma de binarios → instalador firmado → SHA256.
  Uso: .\scripts\release.ps1 -Version 0.2.0
#>
param([Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent

& "$PSScriptRoot\build_engine.ps1" -Version $Version
& "$PSScriptRoot\build_app.ps1"

# Firmar ANTES de empaquetar: SmartScreen y los antivirus miran cada exe, no solo el Setup
foreach ($exe in "build\app\SuperIFTTT.exe", "build\engine\superifttt-engine.exe") {
  signtool sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /f $env:SIGN_PFX /p $env:SIGN_PFX_PASSWORD (Join-Path $Root $exe)
  if ($LASTEXITCODE) { throw "signtool falló en $exe" }
}

& "$PSScriptRoot\build_installer.ps1" -Version $Version -Sign
$setup = Join-Path $Root "build\installer\SuperIFTTT-Setup-$Version.exe"
(Get-FileHash $setup -Algorithm SHA256).Hash.ToLower() + "  " + (Split-Path $setup -Leaf) |
  Set-Content "$setup.sha256"
Write-Host "Release $Version listo: $setup"
