; Inno Setup script: dist\Binjari-Setup.exe, a per-user installer (no admin rights needed).
;
;     iscc /DAppVersion=1.0.0 packaging\windows\binjari.iss
;
; Packs the PyInstaller folder dist\Binjari. Uninstalling keeps %APPDATA%\Binjari (the server
; list) and the passwords in Windows Credential Manager.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F1D3C1E-6B1A-4E7A-9C55-2B8F0B9D7A41}
AppName=Binjari
AppVersion={#AppVersion}
AppVerName=Binjari {#AppVersion}
AppPublisher=oxeunn
AppPublisherURL=https://github.com/oxeunn/binjari
AppSupportURL=https://github.com/oxeunn/binjari/issues
DefaultDirName={localappdata}\Programs\Binjari
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=Binjari-Setup
SetupIconFile=binjari.ico
UninstallDisplayIcon={app}\Binjari.exe
UninstallDisplayName=Binjari
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\Binjari\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Drop files left by an older version before copying the new one.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\Binjari"; Filename: "{app}\Binjari.exe"
Name: "{autodesktop}\Binjari"; Filename: "{app}\Binjari.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Binjari.exe"; Description: "{cm:LaunchProgram,Binjari}"; Flags: nowait postinstall skipifsilent
; The app's own updater runs this installer silently with /RELAUNCH=1 when the user chose
; "Restart to update", and /RELAUNCH=0 when the update installs as the app quits.
Filename: "{app}\Binjari.exe"; Flags: nowait; Check: ShouldRelaunch

[Code]
function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
