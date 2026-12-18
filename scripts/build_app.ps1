<#
  Compila la app Tauri sin empaquetar (el instalador es Inno Setup, no el bundler de Tauri).
  Uso: .\scripts\build_app.ps1
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
Push-Location $Root
try {
  pnpm install --frozen-lockfile
  pnpm check;  if ($LASTEXITCODE) { throw "svelte-check falló" }
  pnpm test;   if ($LASTEXITCODE) { throw "vitest falló (incluye design-lint de temas)" }
  pnpm tauri build --no-bundle
  if ($LASTEXITCODE) { throw "tauri build falló" }
  $dst = Join-Path $Root "build\app"
  New-Item -ItemType Directory -Force $dst | Out-Null
  Copy-Item "src-tauri\target\release\super-ifttt-local.exe" (Join-Path $dst "SuperIFTTT.exe") -Force
  Write-Host "App lista en $dst\SuperIFTTT.exe"
} finally { Pop-Location }
