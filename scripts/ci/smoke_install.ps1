<#
  Prueba de humo del Setup.exe REAL en Windows (CI o una VM limpia):
    instalar en silencio → comprobar archivos y acceso directo → motor --self-test →
    abrir la app → el motor es hijo de la app → la app crea su base de datos →
    matar la app a la fuerza → el motor NO queda huérfano (Job Object) →
    desinstalar → no queda nada (archivos, valor Run, procesos).
  Uso: .\scripts\ci\smoke_install.ps1 -Setup build\installer\SuperIFTTT-Setup-0.0.0-ci.exe
  Sale con error en la primera comprobación que falle.
#>
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = "Stop"
$AppName = "Super IFTTT Local"
$Dir = Join-Path $env:ProgramFiles $AppName
$DataDir = Join-Path $env:APPDATA "SuperIFTTT"
$Log = Join-Path $env:RUNNER_TEMP "smoke-install.log"
if (-not $env:RUNNER_TEMP) { $Log = Join-Path $env:TEMP "smoke-install.log" }

function Check([string]$What, [scriptblock]$Test) {
  if (-not (& $Test)) { throw "FALLO: $What" }
  Write-Host "[OK] $What"
}
function Wait-Until([int]$Seconds, [scriptblock]$Test) {
  $end = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $end) { if (& $Test) { return $true }; Start-Sleep -Milliseconds 500 }
  return $false
}
function Engine-Procs { @(Get-CimInstance Win32_Process -Filter "Name='superifttt-engine.exe'") }

# 1. Instalación silenciosa (como la haría un técnico con un despliegue masivo)
$p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/ALLUSERS",
  "/TASKS=desktopicon", "/LOG=`"$Log`"" -Wait -PassThru
Check "Setup.exe termina con código 0 (es $($p.ExitCode))" { $p.ExitCode -eq 0 }
Check "SuperIFTTT.exe instalado" { Test-Path "$Dir\SuperIFTTT.exe" }
Check "motor instalado en engine\" { Test-Path "$Dir\engine\superifttt-engine.exe" }
Check "Tesseract con spa y eng" {
  (Test-Path "$Dir\tesseract\tesseract.exe") -and (Test-Path "$Dir\tesseract\tessdata\spa.traineddata") -and
  (Test-Path "$Dir\tesseract\tessdata\eng.traineddata") }
$lnk = Join-Path ([Environment]::GetFolderPath("CommonDesktopDirectory")) "$AppName.lnk"
Check "icono en el escritorio" { Test-Path $lnk }
$target = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk).TargetPath
Check "el icono apunta a SuperIFTTT.exe ($target)" { $target -eq "$Dir\SuperIFTTT.exe" }

# 2. El motor instalado funciona por sí solo (sin Python en el equipo)
& "$Dir\engine\superifttt-engine.exe" --self-test
Check "motor instalado: --self-test" { $LASTEXITCODE -eq 0 }
$env:TESSDATA_PREFIX = "$Dir\tesseract\tessdata"
$langs = & "$Dir\tesseract\tesseract.exe" --list-langs 2>&1 | Out-String
Remove-Item Env:\TESSDATA_PREFIX
Check "tesseract.exe instalado arranca (DLL completas)" { $LASTEXITCODE -eq 0 -and $langs -match "spa" }

# 3. Abrir la app como lo haría el usuario
$app = Start-Process "$Dir\SuperIFTTT.exe" -PassThru
Check "el motor arranca como hijo de la app" {
  Wait-Until 30 { Engine-Procs | Where-Object { $_.ParentProcessId -eq $app.Id } } }
Check "la app crea %APPDATA%\SuperIFTTT\superifttt.db" { Wait-Until 30 { Test-Path "$DataDir\superifttt.db" } }
# Con CREATE_NO_WINDOW Windows sigue creando un conhost.exe, pero sin ventana: lo que se
# comprueba es que ni el motor ni su conhost tengan una ventana visible.
Check "ninguna ventana de consola visible para el motor" {
  $ids = @((Engine-Procs).ProcessId)
  $visible = Get-Process -ErrorAction SilentlyContinue | Where-Object {
    $_.MainWindowHandle -ne 0 -and ($_.Id -in $ids -or ($_.ProcessName -eq "conhost" -and $_.Parent -and $_.Parent.Id -in $ids)) }
  -not $visible }
Start-Sleep 3
Check "la app sigue viva tras arrancar" { -not $app.HasExited }

# 4. Cierre brusco de la app (cuelgue, Administrador de tareas): el motor no puede quedar huérfano
Stop-Process -Id $app.Id -Force
Check "motor terminado en menos de 10 s tras matar la app" { Wait-Until 10 { (Engine-Procs).Count -eq 0 } }

# 5. Desinstalación silenciosa
$unins = Get-ChildItem $Dir -Filter "unins*.exe" | Select-Object -First 1
$u = Start-Process $unins.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
Check "desinstalador termina con código 0" { $u.ExitCode -eq 0 }
Check "carpeta de instalación eliminada" { Wait-Until 20 { -not (Test-Path "$Dir\SuperIFTTT.exe") } }
Check "icono del escritorio eliminado" { -not (Test-Path $lnk) }
$run = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue
Check "sin valor de autoarranque en HKCU\...\Run" { -not ($run.PSObject.Properties.Name -match "IFTTT") }
Check "sin procesos de Super IFTTT" {
  (Engine-Procs).Count -eq 0 -and -not (Get-Process SuperIFTTT -ErrorAction SilentlyContinue) }
# En modo silencioso la pregunta «¿borrar también tus datos?» responde No (valor por defecto):
Check "los datos del usuario se conservan si no pidió borrarlos" { Test-Path "$DataDir\superifttt.db" }
Write-Host "Prueba de instalación completa: OK"
