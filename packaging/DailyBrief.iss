; Inno Setup script for the Daily Brief Windows installers.
; Built by packaging\build.ps1, which compiles it twice:
;   DailyBrief-Setup.exe              the app
;   DailyBrief-Setup-with-Widget.exe  the app + the desktop widget, started when you sign in
; Both install the same app (same AppId), so either one upgrades the other.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef Widget
  #define Widget "0"
#endif

#define AppName "Daily Brief"
#define AppExe "DailyBrief.exe"

[Setup]
AppId={{6B0C2F7E-5D1A-4E7B-9C55-1D2B4A7E9F30}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=subedisameer
AppPublisherURL=https://github.com/subedisameer/daily-brief
AppSupportURL=https://github.com/subedisameer/daily-brief/issues
DefaultDirName={localappdata}\Programs\DailyBrief
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist\installers
#if Widget == "1"
OutputBaseFilename=DailyBrief-Setup-with-Widget
#else
OutputBaseFilename=DailyBrief-Setup
#endif
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
#if Widget == "1"
Name: "widgetstartup"; Description: "Show the news &widget when I sign in to Windows"; GroupDescription: "Desktop widget:"
#endif

[Files]
Source: "..\dist\DailyBrief\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Your daily news brief"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{autoprograms}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
#if Widget == "1"
Name: "{autoprograms}\{#AppName} Widget"; Filename: "{app}\{#AppExe}"; Parameters: "--widget"; Comment: "Top stories and markets in a small window"
Name: "{autodesktop}\{#AppName} Widget"; Filename: "{app}\{#AppExe}"; Parameters: "--widget"; Tasks: desktopicon
Name: "{userstartup}\{#AppName} Widget"; Filename: "{app}\{#AppExe}"; Parameters: "--widget"; Tasks: widgetstartup
#endif

[Run]
#if Widget == "1"
Filename: "{app}\{#AppExe}"; Parameters: "--widget"; Description: "Open the Daily Brief widget now"; Flags: nowait postinstall skipifsilent
#endif
Filename: "{app}\{#AppExe}"; Description: "Open Daily Brief now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { an older copy may still be running in the background: stop it so its files can be replaced }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    if (not UninstallSilent) and
       (MsgBox('Also delete your saved stories, read history and settings?'#13#10 +
               '(Choose No to keep them for a future install.)', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then
      DelTree(ExpandConstant('{userappdata}\DailyBrief'), True, True, True);
end;
