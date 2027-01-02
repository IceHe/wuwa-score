[Setup]
AppId=IceHe.WuwaScore
AppName=wuwa-score
AppVersion={#ReleaseVersion}
DefaultDirName={localappdata}\Programs\wuwa-score
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..
OutputBaseFilename=wuwa-score-Setup
SetupIconFile=..\wuwa_score\wuwa-score.ico
UninstallDisplayIcon={app}\wuwa-score.exe
Compression=lzma2/fast
SolidCompression=yes
DisableProgramGroupPage=yes
CloseApplications=yes

[Files]
Source: "..\dist\wuwa-score\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\wuwa-score"; Filename: "{app}\wuwa-score.exe"
Name: "{autodesktop}\wuwa-score"; Filename: "{app}\wuwa-score.exe"

[Run]
Filename: "{app}\wuwa-score.exe"; Description: "Start wuwa-score"; Flags: nowait postinstall skipifsilent
