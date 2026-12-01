; ATLAS HCM single-EXE installer (Inno Setup 6.5+). Built by build.ps1; see INSTALLER_PLAN.md.
;
;   ATLAS-HCM-Setup-<ver>-x64.exe                     interactive install / upgrade / repair
;   ... /REPAIR                                        re-check and repair, keeps data
;   ... /KEEPDATA                                      explicit keep-data (default; DataDir never wiped)
;   ... /DRYRUN  (or env ATLAS_SETUP_DRYRUN=1)         run every check, stop before any change
;   ... /VERYSILENT /SUPPRESSMSGBOXES /ANSWERS=a.json  unattended (secrets only in the answers file)
;       optional: /APIPORT= /BIND= /SQLSERVER= /SQLPORT= /SQLINSTANCE= /SQLAUTH=windows|sql /SQLUSER=
;                 /DBNAME= /DATADIR= /FIREWALL=0|1 /ADMINUSER= /WAPORT= /PGPORT= /AICHAT= /AIEMBED= /COMPONENTS=
;                 /WAMODE=native|docker  (default native: Node + PostgreSQL; docker = Compose opt-in)
;                 /SQLINSTALL=auto|1|0  (auto: install SQL Server 2025 Express when this computer has none)
;   Exit code on a failed step = 100 + step number (S06 -> 106); details in <DataDir>\logs\install_repair.log
;   Upgrade strategy: same AppId + UsePreviousAppDir; [InstallDelete] only named trees under {app};
;   DataDir (%ProgramData% or D:\ATLAS-HCM-Data) is never deleted. Port pre-check via AtlasProbe
;   (GetExtendedTcpTable + exclusive bind). See INSTALLER_UPGRADE_PORTS.md.

#ifndef AppVersion
  #define AppVersion "3.0.24"
#endif
#ifndef StagingDir
  #define StagingDir "build\staging"
#endif
#ifndef OutputDir
  #define OutputDir "build\output"
#endif
#ifndef DefaultApiPort
  #define DefaultApiPort "3389"
#endif
#ifndef IncludeWhatsApp
  #if DirExists(AddBackslash(StagingDir) + "evolution-api")
    #define IncludeWhatsApp 1
  #else
    #define IncludeWhatsApp 0
  #endif
#endif

[Setup]
AppId={{6F1C2A7E-3B44-4C1E-9A57-2D9E8B0C4A11}
AppName=ATLAS HCM
AppVersion={#AppVersion}
AppVerName=ATLAS HCM {#AppVersion}
AppPublisher=ATLAS HCM
VersionInfoVersion={#AppVersion}
VersionInfoProductName=ATLAS HCM
DefaultDirName={autopf}\ATLAS HCM
DefaultGroupName=ATLAS HCM
DisableProgramGroupPage=yes
DisableDirPage=auto
UsePreviousAppDir=yes
OutputDir={#OutputDir}
OutputBaseFilename=ATLAS-HCM-Setup-{#AppVersion}-x64
#ifdef FastCompile
Compression=zip/1
#else
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
#endif
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
MinVersion=10.0.17763
WizardStyle=modern dynamic
WizardSizePercent=120
SetupLogging=yes
CloseApplications=no
RestartApplications=no
ShowLanguageDialog=auto
UninstallDisplayName=ATLAS HCM {#AppVersion}
#ifdef Sign
SignTool=atlassign
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Types]
Name: "full"; Description: "Full installation (application, WhatsApp gateway, local AI)"
Name: "core"; Description: "Application only"
Name: "custom"; Description: "Custom"; Flags: iscustom

[Components]
Name: "core"; Description: "ATLAS HCM application and API (required)"; Types: full core custom; Flags: fixed
#if IncludeWhatsApp
Name: "whatsapp"; Description: "WhatsApp gateway (native Evolution API by default; /WAMODE=docker for Compose)"; Types: full
#endif
Name: "ai"; Description: "Local AI (Ollama and models, about 4 GB download)"; Types: full

[InstallDelete]
; Upgrades replace code wholesale so no stale module or migration survives.
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\app\src"
Type: filesandordirs; Name: "{app}\app\migrations"
Type: filesandordirs; Name: "{app}\app\sql"

[Files]
Source: "{#StagingDir}\bin\AtlasProbe.exe"; Flags: dontcopy
Source: "{#StagingDir}\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StagingDir}\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StagingDir}\bin\*"; DestDir: "{app}\bin"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StagingDir}\install-manifest.json"; DestDir: "{app}"; Flags: ignoreversion
#if IncludeWhatsApp
Source: "{#StagingDir}\evolution-api\*"; DestDir: "{app}\evolution-api"; Components: whatsapp; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StagingDir}\docker\evolution\*"; DestDir: "{app}\docker\evolution"; Components: whatsapp; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Dirs]
Name: "{app}\setup"

[INI]
Filename: "{app}\ATLAS HCM.url"; Section: "InternetShortcut"; Key: "URL"; String: "{code:GetAppUrl}"; Flags: uninsdeletesection

[Icons]
Name: "{group}\ATLAS HCM"; Filename: "{app}\ATLAS HCM.url"
Name: "{group}\Repair ATLAS HCM"; Filename: "{app}\setup\ATLAS-HCM-Setup.exe"; Parameters: "/REPAIR"
Name: "{group}\ATLAS HCM logs"; Filename: "{code:GetLogDir}"

[Run]
Filename: "{code:GetAppUrl}"; Description: "Open ATLAS HCM in the browser"; Flags: postinstall shellexec nowait skipifsilent; Check: InstallSucceeded

[UninstallDelete]
Type: files; Name: "{app}\bin\*.xml"
Type: files; Name: "{app}\bin\AtlasWhatsApp.exe"
Type: files; Name: "{app}\bin\AtlasOllama.exe"
Type: filesandordirs; Name: "{app}\bin\service"
Type: filesandordirs; Name: "{app}\setup"
Type: filesandordirs; Name: "{app}\ollama"
Type: filesandordirs; Name: "{app}\evolution-api"
Type: files; Name: "{app}\ATLAS HCM.url"

[Code]
#include "code\Common.iss"
#include "code\Dependencies.iss"
#include "code\Detection.iss"
#include "code\Pages.iss"
#include "code\Steps.iss"

function InstallSucceeded: Boolean;
begin
  Result := not StepFailed;
end;

function GetAppUrl(Param: String): String;
begin
  Result := 'http://localhost:' + ApiPortValue + '/';
end;

function GetLogDir(Param: String): String;
begin
  Result := LogDir;
end;

function HasSwitch(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then Result := True;
end;

function InitializeSetup: Boolean;
begin
  Result := True;
  EarlyLog := TStringList.Create;
  RunId := GetDateTimeString('yyyymmddhhnnss', #0, #0);
  DryRun := HasSwitch('/DRYRUN') or (GetEnv('ATLAS_SETUP_DRYRUN') = '1');
  RepairRequested := HasSwitch('/REPAIR');
  ExtractTemporaryFile('AtlasProbe.exe');
  ProbeExe := ExpandConstant('{tmp}\AtlasProbe.exe');
  RegisterDeps;
  DetectInstallState;
  WhatsAppRunning := PortAnswered(8080) and not ServiceExists(SERVICE_WA);
  OllamaRunning := PortAnswered(11434) and not ServiceExists(SERVICE_AI);
  LogInfo('S01', 'Setup {#AppVersion} started (dry run: ' + JsonBool(DryRun) + ', silent: ' + JsonBool(WizardSilent) + ')');
  if Mode = 'blocked' then
  begin
    SuppressibleMsgBox(DetectSummary + #13#10 + 'Downgrades are not supported.', mbError, MB_OK, IDOK);
    Result := False;
  end
  else if WizardSilent and (Mode = 'clean') and (AnswersFile = '') then
  begin
    Log('A silent new installation needs /ANSWERS=<file> with the SQL and administrator passwords.');
    Result := False;
  end;
end;

procedure InitializeWizard;
begin
  SystemPage := CreateOutputMsgMemoPage(wpWelcome, 'System check', 'Setup checked this computer.', 'Results:', '');
  DataDirPage := CreateInputDirPage(wpSelectDir, 'Data folder',
    'Where should ATLAS HCM keep settings, documents, logs and backups?',
    'The data folder is kept when ATLAS HCM is upgraded or uninstalled.', False, '');
  DataDirPage.Add('');
  DataDirPage.Values[0] := ExpandConstant('{param:DATADIR|}');
  if DataDirPage.Values[0] = '' then DataDirPage.Values[0] := DataDir;
  CreateDbPage(wpSelectComponents);
  CreatePortPage(DbPage.ID);
  CreateAdminPage(PortPage.ID);
  CreateOptionsPage(AdminPage.ID);
  if Mode = 'adopt' then PrefillFromSettings(LegacyEnv)
  else if HasExistingConfig then PrefillFromSettings(EnvFile);
  DownloadPage := CreateDownloadPage('Downloading prerequisites', 'Setup is downloading and verifying the missing components.', @OnDownloadProgress);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if PageID = DataDirPage.ID then Result := IsUpgradeLike
  else if PageID = DbPage.ID then Result := HasExistingConfig
  else if PageID = PortPage.ID then Result := Mode = 'repair'
  else if PageID = AdminPage.ID then Result := Mode <> 'clean'
  else if PageID = OptionsPage.ID then
    Result := ((Mode = 'repair') and not NeedsPgPassword)
      or not (WizardIsComponentSelected('whatsapp') or WizardIsComponentSelected('ai'))
  else if PageID = wpSelectComponents then Result := Mode = 'repair';
end;

procedure CurPageChanged(CurPageID: Integer);
var
  Text: String;
begin
  if CurPageID = SystemPage.ID then
    SystemPage.RichEditViewer.Text := SystemReport
  else if CurPageID = wpFinished then
  begin
    if DryRun then
      Text := 'Dry run finished. Nothing was installed or changed.'
    else if StepFailed then
      Text := 'ATLAS HCM was not fully installed (step ' + FailedStep + ', ' + FailedCode + ').' + #13#10 +
        'Details: ' + AddBackslash(LogDir) + 'install_repair.log' + #13#10 +
        'Fix the problem, then run "Repair ATLAS HCM" from the Start menu.'
    else
    begin
      Text := 'ATLAS HCM is running at ' + GetAppUrl('') + #13#10;
      if ComponentWarnings <> '' then Text := Text + #13#10 + 'Optional components need attention:' + #13#10 + ComponentWarnings;
      if RepairSummary <> '' then Text := Text + #13#10 + 'Checks to review:' + #13#10 + RepairSummary;
      Text := Text + #13#10 + 'Log: ' + AddBackslash(LogDir) + 'install_repair.log';
    end;
    WizardForm.FinishedLabel.Caption := Text;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Msg: String;
begin
  Result := True;
  if CurPageID = SystemPage.ID then
  begin
    if SystemBlocker <> '' then
    begin
      SuppressibleMsgBox(SystemBlocker, mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if CurPageID = DataDirPage.ID then
  begin
    DataDir := RemoveBackslashUnlessRoot(Trim(DataDirPage.Values[0]));
    if Pos(Lowercase(AddBackslash(WizardDirValue)), Lowercase(AddBackslash(DataDir))) = 1 then
    begin
      SuppressibleMsgBox('Choose a data folder outside the program folder; it must survive upgrades.', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if (CurPageID = DbPage.ID) and SqlInstallChosen then
  begin
    if Trim(DbName.Text) = '' then
    begin
      SuppressibleMsgBox('Enter a database name.', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if CurPageID = DbPage.ID then
  begin
    if not DbVerified then TestDatabase;
    Result := DbVerified;
    if not Result then
      SuppressibleMsgBox('The database check did not pass:' + #13#10 + DbStatus.Caption, mbError, MB_OK, IDOK);
  end
  else if CurPageID = PortPage.ID then
  begin
    if not PortVerified then TestPort;
    Result := PortVerified;
    if not Result then
      SuppressibleMsgBox('The port check did not pass:' + #13#10 + PortStatus.Caption, mbError, MB_OK, IDOK);
  end
  else if CurPageID = AdminPage.ID then
  begin
    Msg := '';
    if Length(Trim(AdminPage.Values[0])) < 3 then Msg := 'Enter a user name of at least 3 characters.'
    else if not StrongPassword(AdminPage.Values[1]) then Msg := 'Use at least 12 characters with letters and digits.'
    else if AdminPage.Values[1] <> AdminPage.Values[2] then Msg := 'The passwords do not match.';
    if Msg <> '' then
    begin
      SuppressibleMsgBox(Msg, mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if CurPageID = OptionsPage.ID then
  begin
    if NeedsPgPassword and (OptionsPage.Values[2] = '') then
    begin
      if FindPgBin = '' then Msg := 'Choose a password for the new PostgreSQL superuser (postgres).'
      else Msg := 'Enter the password of the existing PostgreSQL superuser (postgres).';
      SuppressibleMsgBox(Msg, mbError, MB_OK, IDOK);
      Result := False;
    end;
  end
  else if CurPageID = wpReady then
  begin
    EvaluateDeps;
    if not DryRun then Result := DownloadMissingDeps;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  I: Integer;
begin
  Result := 'Mode:' + NewLine + Space + Mode + ' - ' + DetectSummary + NewLine + NewLine + MemoDirInfo + NewLine + NewLine +
    'Data folder:' + NewLine + Space + DataDir + NewLine + NewLine;
  if SqlInstallChosen then
    Result := Result + 'Database:' + NewLine + Space + 'install SQL Server 2025 Express on this computer (default instance, port 1433, ' +
      'Windows authentication)' + NewLine + Space + 'and create database ' + Trim(DbName.Text) + NewLine + NewLine
  else if not HasExistingConfig then
  begin
    Result := Result + 'Database:' + NewLine + Space + Trim(DbServer.Text);
    if Trim(DbInstance.Text) <> '' then Result := Result + '\' + Trim(DbInstance.Text);
    Result := Result + ', port ' + Trim(DbPort.Text) + ', database ' + Trim(DbName.Text) + ' (' + DbState + ')' + NewLine + Space;
    if IsWindowsAuth then Result := Result + 'Windows authentication' else Result := Result + 'SQL login ' + Trim(DbUser.Text) + ', password ********';
    Result := Result + NewLine + NewLine;
  end
  else
    Result := Result + 'Database:' + NewLine + Space + 'existing settings are kept; a COPY_ONLY backup is taken first' + NewLine + NewLine;
  Result := Result + 'Application:' + NewLine + Space + GetAppUrl('') + ' (listening on ' + BindAddress + ')';
  if ApiFirewall.Checked then Result := Result + ', firewall opened for Domain/Private';
  Result := Result + NewLine + NewLine + MemoComponentsInfo + NewLine;
  EvaluateDeps;
  for I := 0 to GetArrayLength(Deps) - 1 do
    if Deps[I].Needed then Result := Result + NewLine + Space + 'Will download and install: ' + Deps[I].Name;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I: Integer;
  Err: String;
begin
  Result := '';
  NeedsRestart := False;
  if not IsUpgradeLike then DataDir := RemoveBackslashUnlessRoot(Trim(DataDirPage.Values[0]));
  if DryRun then
  begin
    OpenLogDir(ExpandConstant('{%TEMP}\ATLAS-HCM-Setup'));
    EvaluateDeps;
    for I := 0 to GetArrayLength(Deps) - 1 do
      if Deps[I].Needed then LogInfo('S02', 'Dry run: would install ' + Deps[I].Name + ' from ' + Deps[I].Url);
    LogInfo('S01', 'Dry run: mode ' + Mode + ', data folder ' + DataDir + ', port ' + ApiPortValue + '. Stopping before any change.');
    Result := 'Dry run finished. Nothing was installed or changed.' + #13#10 + 'Checks and plan: ' + AddBackslash(LogDir) + 'install_repair.log';
    Exit;
  end;
  OpenLogDir(AddBackslash(DataDir) + 'logs');
  SetState('State', 'Installing');
  SetState('DataDir', DataDir);
  SetState('LastRunId', RunId);

  if WizardSilent then
  begin
    if not PortVerified and (Mode <> 'repair') and not TestPort then
    begin
      FailStep('S01', 'E501', PortStatus.Caption, 0, '');
      Result := PortStatus.Caption;
      Exit;
    end;
    if not HasExistingConfig and not SqlInstallChosen and IsWindowsAuth and not DbVerified and not TestDatabase then
    begin
      FailStep('S01', 'E301', DbStatus.Caption, 0, '');
      Result := DbStatus.Caption;
      Exit;
    end;
  end;

  EvaluateDeps;
  for I := 0 to GetArrayLength(Deps) - 1 do
    if Deps[I].Needed then
    begin
      Err := '';
      if not Deps[I].Ready then Err := FetchDep(Deps[I]);
      if Err = '' then Err := InstallDep(Deps[I], PgPassword, IntToStr(StrToIntDef(OptionsPage.Values[1], 5432)));
      if Err <> '' then
      begin
        FailStep('S02', Copy(Err, 1, 4), Deps[I].Name + ': ' + Err, 0, '');
        Result := Deps[I].Name + ':' + #13#10 + Err;
        Exit;
      end;
    end;
  if SqlInstallChosen then
  begin
    for I := 1 to 24 do
    begin
      if TestDatabase then Break;
      Sleep(5000);
    end;
    if not DbVerified then
    begin
      FailStep('S02', 'E301', 'SQL Server Express was installed but does not accept connections yet: ' + DbStatus.Caption, 0, '');
      Result := 'SQL Server Express does not accept connections yet. Restart Windows, then run "Repair ATLAS HCM".';
      Exit;
    end;
  end;
  StepStop;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not DryRun then
  begin
    RunPostInstall;
    if StepFailed then
      SuppressibleMsgBox('ATLAS HCM was not fully installed (step ' + FailedStep + ', ' + FailedCode + ').' + #13#10 +
        'Details: ' + AddBackslash(LogDir) + 'install_repair.log', mbError, MB_OK, IDOK);
  end;
end;

function NeedRestart: Boolean;
begin
  Result := RebootNeeded;
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := CustomExitCode;
end;

procedure UninstallService(const Name: String);
var
  Exe: String;
  Code: Integer;
begin
  Exe := ExpandConstant('{app}\bin\') + Name + '.exe';
  if FileExists(Exe) then
  begin
    Exec(Exe, 'stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Exec(Exe, 'uninstall', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Port, Data: String;
  Code: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    UninstallService(SERVICE_AI);
    UninstallService(SERVICE_WA);
    UninstallService(SERVICE_API);
    if RegQueryStringValue(HKLM, STATE_KEY, 'ApiPort', Port) then
      Exec(ExpandConstant('{sys}\netsh.exe'), 'advfirewall firewall delete rule name="ATLAS HCM (TCP ' + Port + ')"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    if not RegQueryStringValue(HKLM, STATE_KEY, 'DataDir', Data) then Data := '(unknown)';
    RegDeleteKeyIncludingSubkeys(HKLM, STATE_KEY);
    if not UninstallSilent then
      MsgBox('ATLAS HCM was removed. Your data folder (' + Data + ') and the SQL Server database were kept.', mbInformation, MB_OK);
  end;
end;
