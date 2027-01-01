; Inno Setup script. Build with: iscc /DVersion=x.y.z packaging\portwarren.iss
[Setup]
AppId={{6F1C7B52-9A4E-4D0B-9E0A-2C5B7D8E4F31}
AppName=PortWarren
AppVersion={#Version}
AppPublisher=Majid Rafei
AppPublisherURL=https://github.com/majid-rafei/portwarren
DefaultDirName={autopf}\PortWarren
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
SetupIconFile=..\build\portwarren.ico
UninstallDisplayIcon={app}\PortWarren.exe
OutputDir=..\dist
OutputBaseFilename=PortWarren-{#Version}-setup
Compression=lzma2
SolidCompression=yes

[Files]
Source: "..\dist\PortWarren\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked

[Icons]
Name: "{autoprograms}\PortWarren"; Filename: "{app}\PortWarren.exe"
Name: "{autodesktop}\PortWarren"; Filename: "{app}\PortWarren.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PortWarren.exe"; Description: "Start PortWarren"; Flags: nowait postinstall skipifsilent

[Registry]
; Remove the "Start at login" entry, if the app added one, when uninstalling.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "PortWarren"; ValueType: none; Flags: uninsdeletevalue dontcreatekey
