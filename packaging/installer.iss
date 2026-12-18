; Instalador de RCAN Studio (Inno Setup 6).
; Lo genera scripts/build.ps1 tras compilar con PyInstaller; también se puede compilar a mano:
;   ISCC.exe /DAppVersion=0.4.1 packaging\installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "RCAN Studio"
#define AppExe "RCAN Studio.exe"
#define AppPublisher "Valentino Martínez Linares"
#define AppUrl "https://github.com/valentinomrtz/ReverseCanEngineering"

[Setup]
; AppId identifica la aplicación entre versiones: no cambiarlo o las actualizaciones se instalarán aparte.
AppId={{48C93358-01A9-4657-9BF2-165285D766CD}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Por defecto se instala solo para el usuario actual (sin pedir administrador); el diálogo permite
; instalar para todos los usuarios.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=RCAN-Studio-{#AppVersion}-Setup
SetupIconFile=reversecan.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=Instalador de {#AppName}

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "assoc"; Description: "Abrir los proyectos .rcproj con {#AppName}"; GroupDescription: "Asociaciones:"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Restos del nombre anterior (ReverseCAN Studio, hasta la 0.4.0): mismo AppId, así que se actualiza encima.
Type: files; Name: "{app}\ReverseCAN Studio.exe"
Type: files; Name: "{autoprograms}\ReverseCAN Studio.lnk"
Type: files; Name: "{autoprograms}\ReverseCAN Studio (simulador).lnk"
Type: files; Name: "{autodesktop}\ReverseCAN Studio.lnk"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autoprograms}\{#AppName} (simulador)"; Filename: "{app}\{#AppExe}"; Parameters: "--demo"; \
  Comment: "Arranca con el vehículo simulado y el DBC de ejemplo"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\ReverseCAN.Project"; Flags: deletekey dontcreatekey
; Asociación de ficheros de proyecto. En HKA = HKCU (instalación por usuario) o HKLM (para todos).
Root: HKA; Subkey: "Software\Classes\.rcproj"; ValueType: string; ValueName: ""; ValueData: "RCAN.Project"; \
  Flags: uninsdeletevalue; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\RCAN.Project"; ValueType: string; ValueName: ""; \
  ValueData: "Proyecto de RCAN Studio"; Flags: uninsdeletekey; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\RCAN.Project\DefaultIcon"; ValueType: string; ValueName: ""; \
  ValueData: """{app}\{#AppExe}"",0"; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\RCAN.Project\shell\open\command"; ValueType: string; ValueName: ""; \
  ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: assoc

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
