<#
  Genera build\installer\SuperIFTTT-Setup-<ver>.exe
  Requisitos: build\app, build\engine, vendor\tesseract (ver vendor\README.md), Inno Setup 6.3+
  Uso: .\scripts\build_installer.ps1 -Version 0.1.0 [-Sign]
#>
param([Parameter(Mandatory)][string]$Version, [switch]$Sign)
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent

foreach ($p in "build\app\SuperIFTTT.exe", "build\engine\superifttt-engine.exe",
               "vendor\tesseract\tesseract.exe", "vendor\tesseract\tessdata\spa.traineddata",
               "vendor\tesseract\tessdata\eng.traineddata") {
  if (-not (Test-Path (Join-Path $Root $p))) { throw "Falta $p" }
}

# Bootstrapper de WebView2 (~2 MB): solo se ejecuta si el equipo no tiene el runtime
$redist = Join-Path $Root "build\redist"
New-Item -ItemType Directory -Force $redist | Out-Null
$wv2 = Join-Path $redist "MicrosoftEdgeWebview2Setup.exe"
if (-not (Test-Path $wv2)) {
  Invoke-WebRequest "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $wv2
}

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
$isccArgs = @("/DAppVersion=$Version", "/DSourceRoot=$Root")
if ($Sign) {
  if (-not $env:SIGN_PFX) { throw "Define SIGN_PFX y SIGN_PFX_PASSWORD" }
  $isccArgs += "/DSIGN"
  $isccArgs += "/Ssigntool=signtool.exe sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /f `"$env:SIGN_PFX`" /p $env:SIGN_PFX_PASSWORD `$f"
}
& $iscc @isccArgs (Join-Path $PSScriptRoot "installer\SuperIFTTT.iss")
if ($LASTEXITCODE) { throw "ISCC falló" }
