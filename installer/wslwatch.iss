; WSL Watch installer (Inno Setup 6). Built by `python build_exe.py --installer`, which passes AppVersion.
; Installs for the current user only, so it needs no admin rights. Uninstall from Settings > Apps.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "WSL Watch"
#define AppExe "WSL Watch.exe"
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"

[Setup]
; Never change AppId: upgrades and uninstall find earlier installs by it.
AppId={{036D94A7-E2F5-49A1-80ED-3B9E9FE57F89}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Stephen Munro
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=WSL Watch Setup {#AppVersion}
SetupIconFile=..\build\raccoon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; Close a running copy before replacing or removing its files.
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "autostart"; Description: "Start {#AppName} when I sign in to Windows"
Name: "desktopicon"; Description: "Add a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; The same per-user entry the app's own "Start with Windows" switch writes, so the two always agree.
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "{#AppName}"; \
  ValueData: """{app}\{#AppExe}"" --hidden"; Tasks: autostart
; The app was called WSL CertSync before 0.2.0; its entry points at a program that no longer exists.
Root: HKCU; Subkey: "{#RunKey}"; ValueType: none; ValueName: "WSL CertSync"; Flags: deletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im ""{#AppExe}"""; Flags: runhidden; RunOnceId: "StopApp"

[Code]
// Uninstall: always remove the Start with Windows entry (the user may have turned it on from inside the app),
// then offer to delete the settings too. A silent uninstall keeps them.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Dir: string;
begin
  if CurUninstallStep = usUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', '{#AppName}');
  if CurUninstallStep = usPostUninstall then
  begin
    Dir := ExpandConstant('{userappdata}\wsl-watch');
    if DirExists(Dir) and not UninstallSilent() then
      if MsgBox('Also delete your WSL Watch settings?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Dir, True, True, True);
  end;
end;
