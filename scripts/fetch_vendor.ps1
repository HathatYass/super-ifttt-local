<#
  Prepara vendor\tesseract\ (OCR) con versiones FIJADAS y verificadas por SHA256.
  - Tesseract 5.4.0 x64 (build UB Mannheim, Apache-2.0): se extrae con 7-Zip SIN instalarlo
    (no toca el registro ni Program Files) y se copian solo tesseract.exe y sus 26 DLL
    (121 MB → ~28 MB comprimidos en el Setup). Las herramientas de entrenamiento no se incluyen.
  - tessdata_fast spa + eng, fijados a un commit.
  Requisitos: 7-Zip (C:\Program Files\7-Zip\7z.exe; viene en los runners de GitHub).
  Uso: .\scripts\fetch_vendor.ps1
#>
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest es 10× más lento con la barra
$Root = Split-Path $PSScriptRoot -Parent
$Dest = Join-Path $Root "vendor\tesseract"
$Cache = Join-Path $Root "build\cache"

$TessVersion = "5.4.0.20240606"
$TessUrl = "https://github.com/UB-Mannheim/tesseract/releases/download/v$TessVersion/tesseract-ocr-w64-setup-$TessVersion.exe"
$TessSha = "c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9"
$TessdataCommit = "87416418657359cb625c412a48b6e1d6d41c29bd"
$Tessdata = @{
  "spa" = "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464"
  "eng" = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
}
# Cierre de dependencias de tesseract.exe (objdump -p recursivo sobre la build 5.4.0.20240606).
$Dlls = @(
  "libLerc.dll", "libarchive-13.dll", "libb2-1.dll", "libbz2-1.dll", "libcrypto-3-x64.dll", "libdeflate.dll",
  "libexpat-1.dll", "libgcc_s_seh-1.dll", "libgif-7.dll", "libiconv-2.dll", "libjbig-0.dll", "libjpeg-8.dll",
  "libleptonica-6.dll", "liblz4.dll", "liblzma-5.dll", "libopenjp2-7.dll", "libpng16-16.dll",
  "libsharpyuv-0.dll", "libstdc++-6.dll", "libtesseract-5.dll", "libtiff-6.dll", "libwebp-7.dll",
  "libwebpmux-3.dll", "libwinpthread-1.dll", "libzstd.dll", "zlib1.dll"
)

function Get-Verified([string]$Url, [string]$Sha, [string]$File) {
  if (-not (Test-Path $File) -or (Get-FileHash $File -Algorithm SHA256).Hash.ToLower() -ne $Sha) {
    Write-Host "Descargando $Url"
    Invoke-WebRequest $Url -OutFile $File
  }
  $got = (Get-FileHash $File -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $Sha) { Remove-Item $File; throw "SHA256 incorrecto para $(Split-Path $File -Leaf): $got" }
}

New-Item -ItemType Directory -Force $Cache | Out-Null
$setup = Join-Path $Cache "tesseract-$TessVersion.exe"
Get-Verified $TessUrl $TessSha $setup

$sevenZip = @("$env:ProgramFiles\7-Zip\7z.exe", (Get-Command 7z -ErrorAction SilentlyContinue).Source) |
  Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $sevenZip) { throw "Instala 7-Zip (https://www.7-zip.org) para extraer Tesseract sin instalarlo" }

$tmp = Join-Path $Cache "tesseract-x"
Remove-Item -Recurse -Force $tmp, $Dest -ErrorAction SilentlyContinue
& $sevenZip x -y "-o$tmp" $setup | Out-Null
if ($LASTEXITCODE) { throw "7-Zip no pudo extraer el instalador de Tesseract" }

New-Item -ItemType Directory -Force (Join-Path $Dest "tessdata") | Out-Null
foreach ($f in @("tesseract.exe") + $Dlls) { Copy-Item (Join-Path $tmp $f) $Dest }
Copy-Item (Join-Path $tmp "doc\LICENSE") (Join-Path $Dest "LICENSE.txt")
foreach ($lang in $Tessdata.Keys) {
  $url = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/$TessdataCommit/$lang.traineddata"
  Get-Verified $url $Tessdata[$lang] (Join-Path $Dest "tessdata\$lang.traineddata")
}
Remove-Item -Recurse -Force $tmp

# Prueba real: si falta una DLL, Windows no arranca el exe y esto falla aquí, no en casa del cliente.
$env:TESSDATA_PREFIX = Join-Path $Dest "tessdata"
$langs = & (Join-Path $Dest "tesseract.exe") --list-langs 2>&1 | Out-String
if ($LASTEXITCODE -or $langs -notmatch "spa" -or $langs -notmatch "eng") { throw "tesseract.exe no funciona: $langs" }
$mb = [math]::Round(((Get-ChildItem $Dest -Recurse | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "vendor\tesseract listo ($mb MB, spa + eng)"
