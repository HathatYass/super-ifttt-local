; ════════════════════════════════════════════════════════════════════════
;  Super IFTTT Local — instalador (Inno Setup 6.3+)
;
;  Compilar (lo hace scripts\build_installer.ps1):
;    iscc /DAppVersion=0.1.0 /DSourceRoot=C:\src\super-ifttt-local scripts\installer\SuperIFTTT.iss
;    + firma:  /DSIGN "/Ssigntool=signtool.exe sign /fd sha256 /tr http://timestamp.digicert.com /td sha256 /f cert.pfx /p ***** $f"
;
;  Entrada (generada por build_app.ps1 y build_engine.ps1):
;    build\app\SuperIFTTT.exe               Tauri (--no-bundle)
;    build\engine\*                          Nuitka --standalone
;    vendor\tesseract\*                      tesseract.exe + DLLs + tessdata\{spa,eng}
;    build\redist\MicrosoftEdgeWebview2Setup.exe
;  Salida:
;    build\installer\SuperIFTTT-Setup-<versión>.exe
; ════════════════════════════════════════════════════════════════════════

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef SourceRoot
  #define SourceRoot "..\.."
#endif

#define AppName      "Super IFTTT Local"
#define AppExe       "SuperIFTTT.exe"
#define EngineExe    "superifttt-engine.exe"
#define AppPublisher "Super IFTTT"            ; SUPUESTO S-16: razón social pendiente
#define DataDirName  "SuperIFTTT"             ; %APPDATA%\SuperIFTTT (S-01)
; Identificador estable: NO cambiar nunca (lo usan las actualizaciones in situ)
#define AppGuid      "{{8F3C2A51-6B7E-4D1F-9C0A-2E5B7D9F1A34}"
; Runtime WebView2 Evergreen (clave de cliente de EdgeUpdate)
#define WV2Key       "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

[Setup]
AppId={#AppGuid}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

; Por defecto instalación para todos los usuarios (Program Files, requiere admin).
; El diálogo permite instalar "solo para mí" sin admin → %LOCALAPPDATA%\Programs.
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=commandline dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto

; Solo Windows 10 1809+ x64 (mínimo soportado por WebView2)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763

WizardStyle=modern
SetupIconFile={#SourceRoot}\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
; LicenseFile: añadir el EULA en RTF cuando exista (S-16)

OutputDir={#SourceRoot}\build\installer
OutputBaseFilename=SuperIFTTT-Setup-{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
LZMANumBlockThreads=4

; Actualizaciones: cerrar la app si está abierta (Restart Manager + taskkill en [Code])
CloseApplications=force
RestartApplications=no
SetupMutex=SuperIFTTTSetupMutex

#ifdef SIGN
SignTool=signtool
SignedUninstaller=yes
#endif

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
es.DesktopIcon=Crear un icono en el &escritorio
en.DesktopIcon=Create a &desktop icon
es.InstallingWebView2=Instalando el componente Microsoft WebView2…
en.InstallingWebView2=Installing Microsoft WebView2 runtime…
es.WebView2Failed=No se pudo instalar Microsoft WebView2 (código %1). Super IFTTT Local lo necesita para mostrar su ventana.%n%nInstálelo desde https://go.microsoft.com/fwlink/p/?LinkId=2124703 y vuelva a ejecutar este instalador.
en.WebView2Failed=Microsoft WebView2 could not be installed (code %1).
es.DeleteData=¿Eliminar también las reglas, el historial, los ajustes y las contraseñas guardadas de Super IFTTT Local?%n%nSi va a reinstalar, pulse «No» para conservarlos.
en.DeleteData=Also delete rules, history, settings and saved passwords?
es.LaunchApp=Abrir Super IFTTT Local
en.LaunchApp=Launch Super IFTTT Local

[Tasks]
; Marcada por defecto: el usuario final entra por el icono del escritorio
Name: "desktopicon"; Description: "{cm:DesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceRoot}\build\app\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\build\engine\*"; DestDir: "{app}\engine"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\vendor\tesseract\*"; DestDir: "{app}\tesseract"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\build\redist\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2

[InstallDelete]
; Actualización: borrar el motor anterior completo (Nuitka cambia nombres de DLL entre versiones)
Type: filesandordirs; Name: "{app}\engine"

;; AppUserModelID = "identifier" de tauri.conf.json. Sin él, Windows atribuye los toasts
;; a otro programa (o no los muestra) y no se agrupan bajo «Super IFTTT Local».
[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "es.superifttt.local"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "es.superifttt.local"; Tasks: desktopicon

[Run]
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "{cm:InstallingWebView2}"; Check: NeedsWebView2; AfterInstall: CheckWebView2Installed
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchApp}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Sin esto el desinstalador fallaría con archivos en uso
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM {#AppExe}"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM {#EngineExe}"; Flags: runhidden; RunOnceId: "KillEngine"

[Registry]
; El autoarranque lo gestiona la app (S-02). El desinstalador solo lo limpia.
; tauri-plugin-autostart usa el productName como nombre del valor; se borran ambas variantes.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#AppName}"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "super-ifttt-local"; Flags: uninsdeletevalue

[Code]
function WebView2Version(): String;
var V: String;
begin
  Result := '';
  if RegQueryStringValue(HKLM, '{#WV2Key}', 'pv', V) and (V <> '') and (V <> '0.0.0.0') then Result := V
  else if RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', V)
       and (V <> '') and (V <> '0.0.0.0') then Result := V;
end;

function NeedsWebView2(): Boolean;
begin
  Result := WebView2Version() = '';
end;

procedure CheckWebView2Installed();
begin
  if NeedsWebView2() then
    { SuppressibleMsgBox: en /VERYSILENT /SUPPRESSMSGBOXES (despliegue masivo) no bloquea
      esperando un clic; el aviso queda en el archivo /LOG de la instalación. }
    SuppressibleMsgBox(FmtMessage(CustomMessage('WebView2Failed'), ['-']), mbError, MB_OK, IDOK);
end;

{ Antes de copiar: cerrar instancias abiertas (actualización con la app en la bandeja).
  Matar SuperIFTTT.exe basta (Job Object), el segundo taskkill cubre un motor huérfano. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM {#EngineExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(500);
  Result := '';
end;

{ Desinstalación: los datos del usuario se CONSERVAN salvo que diga que sí.
  En modo silencioso (/SILENT, despliegues) nunca se borran. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Code: Integer; DataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\{#DataDirName}');
    if DirExists(DataDir) and not UninstallSilent() then
      if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        { Primero las contraseñas del Administrador de credenciales (necesita el motor, aún instalado) }
        Exec(ExpandConstant('{app}\engine\{#EngineExe}'), '--purge-secrets --data-dir "' + DataDir + '"',
             '', SW_HIDE, ewWaitUntilTerminated, Code);
        DelTree(DataDir, True, True, True);
      end;
  end;
end;
