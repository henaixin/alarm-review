#define MyAppName "AlarmReview"
#ifndef MyAppVersion
  #define MyAppVersion "0.7.0"
#endif
#define MyAppPublisher "AlarmReview"
#define MyAppExeName "AlarmReview.exe"

[Setup]
AppId={{B5E4E7CC-68FA-4B37-9E8B-1A2B3C4D5E6F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\installer-output
OutputBaseFilename=AlarmReview-{#MyAppVersion}-setup
Compression=lzma
SolidCompression=yes
PrivilegesRequired=admin
Uninstallable=yes
WizardStyle=modern

[Files]
Source: "..\dist\AlarmReview\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\config.example.yaml"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\*"; DestDir: "{app}\docs"; Flags: recursesubdirs createallsubdirs ignoreversion

[Dirs]
Name: "{localappdata}\AlarmReview"

[Icons]
Name: "{autodesktop}\AlarmReview"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\AlarmReview"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\操作手册"; Filename: "{app}\docs\操作手册.md"

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--doctor"; Description: "检查 AlarmReview 配置"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
