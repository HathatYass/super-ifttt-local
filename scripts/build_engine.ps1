<#
  Compila el motor Python con Nuitka (--standalone, NO onefile) → build\engine\
  Requisitos: Python 3.12 x64, MSVC Build Tools, scripts\keys\license_public.pem
  Uso: .\scripts\build_engine.ps1 [-Version 0.1.0]
#>
param([string]$Version = "0.1.0")
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Py   = Join-Path $Root "src-python"
$Out  = Join-Path $Root "build\nuitka"
$Dest = Join-Path $Root "build\engine"

# 1. Clave pública de licencias → módulo Python (la privada nunca pasa por aquí)
$pem = Join-Path $PSScriptRoot "keys\license_public.pem"
if (-not (Test-Path $pem)) { throw "Falta $pem (tools\license-issuer\gen_keys.py)" }
$pemText = (Get-Content $pem -Raw).Trim()
Set-Content -Encoding utf8 (Join-Path $Py "superifttt\_license_key.py") `
  "# Generado por build_engine.ps1. NO editar ni versionar.`nPUBLIC_KEY_PEM = b'''$pemText`n'''`n"

# 2. Entorno de build limpio y reproducible
$venv = Join-Path $Root "build\venv-engine"
if (-not (Test-Path $venv)) { py -3.12 -m venv $venv }
$pyExe = Join-Path $venv "Scripts\python.exe"
& $pyExe -m pip install --quiet --upgrade pip
& $pyExe -m pip install --quiet -e "$Py[dev]"

# 3. Nuitka
#  - console mode por defecto: stdin/stdout son el canal JSON-RPC; Rust lo lanza con CREATE_NO_WINDOW
#  - jsonschema_specifications y certifi llevan datos que Nuitka no detecta solo
#  - plugins internos importados explícitamente desde plugins/__init__.py (registry, S-07)
Remove-Item -Recurse -Force $Out, $Dest -ErrorAction SilentlyContinue
& $pyExe -m nuitka `
  --standalone `
  --assume-yes-for-downloads `
  --output-dir=$Out `
  --output-filename=superifttt-engine.exe `
  --include-package=superifttt `
  --include-package-data=jsonschema_specifications `
  --include-package-data=certifi `
  --include-package=truststore `
  --include-module=keyring.backends.Windows `
  --nofollow-import-to=pytest `
  --nofollow-import-to=superifttt.tests `
  --windows-icon-from-ico="$Root\src-tauri\icons\icon.ico" `
  --company-name="Super IFTTT" `
  --product-name="Super IFTTT Local Engine" `
  --file-version=$Version --product-version=$Version `
  --file-description="Motor de reglas de Super IFTTT Local" `
  (Join-Path $Py "engine_entry.py")
if ($LASTEXITCODE -ne 0) { throw "Nuitka falló ($LASTEXITCODE)" }

Move-Item (Join-Path $Out "engine_entry.dist") $Dest

# 4. Autocomprobación del binario compilado (migraciones, plugins, JWT, certifi…)
& (Join-Path $Dest "superifttt-engine.exe") --self-test
if ($LASTEXITCODE -ne 0) { throw "--self-test falló: el motor compilado no es válido" }
Write-Host "Motor listo en $Dest"
