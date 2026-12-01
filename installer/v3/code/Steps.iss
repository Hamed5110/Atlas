// Install steps S03-S15. Every step is idempotent so Repair can simply run them again.

var
  RepairSummary: String;
  ComponentWarnings: String;

function ApiPortValue: String;
begin
  Result := Trim(ApiPort.Text);
end;

function JsonBool(B: Boolean): String;
begin
  if B then Result := 'true' else Result := 'false';
end;

function JsonStringValue(const Text, Key: String): String;
var
  P, I: Integer;
begin
  Result := '';
  P := Pos('"' + Key + '"', Text);
  if P = 0 then Exit;
  P := P + Length(Key) + 2;
  while (P <= Length(Text)) and ((Text[P] = ' ') or (Text[P] = ':') or (Text[P] = #9)) do P := P + 1;
  if (P > Length(Text)) or (Text[P] <> '"') then Exit;
  I := P + 1;
  while (I <= Length(Text)) and (Text[I] <> '"') do
  begin
    if Text[I] = '\' then I := I + 1;
    I := I + 1;
  end;
  Result := Copy(Text, P + 1, I - P - 1);
end;

function AnswersFile: String;
begin
  Result := ExpandConstant('{param:ANSWERS|}');
end;

function PgPassword: String;
var
  S: AnsiString;
begin
  Result := OptionsPage.Values[2];
  if (Result = '') and (AnswersFile <> '') and LoadStringFromFile(AnswersFile, S) then
    Result := JsonStringValue(String(S), 'pg_superpassword');
end;

function BuildAnswers: String;
begin
  Result := '{"data_dir":"' + JsonEsc(DataDir) + '","app_version":"{#AppVersion}","api_port":' + ApiPortValue +
    ',"bind_address":"' + BindAddress + '","components":{"whatsapp":' + JsonBool(WizardIsComponentSelected('whatsapp')) +
    ',"ai":' + JsonBool(WizardIsComponentSelected('ai')) + '}';
  if not HasExistingConfig then
  begin
    Result := Result + ',"sql":{"host":"' + JsonEsc(Trim(DbServer.Text)) + '","port":' + IntToStr(StrToIntDef(Trim(DbPort.Text), 1433)) +
      ',"database":"' + JsonEsc(Trim(DbName.Text)) + '","encrypt":' + JsonBool(DbEncrypt.Checked) +
      ',"trust_server_certificate":' + JsonBool(DbTrust.Checked);
    if IsWindowsAuth then Result := Result + ',"auth":"windows"'
    else Result := Result + ',"auth":"sql","user":"' + JsonEsc(Trim(DbUser.Text)) + '","password":"' + JsonEsc(DbPassword.Text) + '"';
    Result := Result + '}';
  end;
  if Mode = 'clean' then
    Result := Result + ',"admin":{"username":"' + JsonEsc(Trim(AdminPage.Values[0])) + '","password":"' + JsonEsc(AdminPage.Values[1]) + '"}';
  Result := Result + ',"whatsapp":{"port":' + IntToStr(StrToIntDef(OptionsPage.Values[0], 8080)) +
    ',"port_changed":' + JsonBool(StrToIntDef(OptionsPage.Values[0], 8080) <> PrefillWaPort) + '}';
  Result := Result + ',"ai":{"base_url":"http://127.0.0.1:11434","chat_model":"' + JsonEsc(OptionsPage.Values[3]) +
    '","embed_model":"' + JsonEsc(OptionsPage.Values[4]) + '"}}';
end;

function WriteSecretFile(const Name, Content: String): String;
var
  Lines: TArrayOfString;
begin
  Result := ExpandConstant('{tmp}\') + Name;
  SetArrayLength(Lines, 1);
  Lines[0] := Content;
  SaveStringsToUTF8File(Result, Lines, False);
end;

function Icacls(const Args: String): Integer;
begin
  Result := RunHidden(SysExe('icacls.exe'), Args, '');
end;

function ServiceAccount(const Service: String): String;
begin
  Result := 'NT SERVICE\' + Service;
end;

// ------------------------------------------------------------------ S03 stop

procedure StopService(const Name: String);
begin
  if ServiceExists(Name) then
  begin
    LogInfo('S03', 'Stopping service ' + Name);
    RunHidden(SysExe('net.exe'), 'stop ' + Name, '');
  end;
end;

procedure StopLegacy;
begin
  if LegacyTask then
  begin
    LogInfo('S03', 'Disabling scheduled task "' + LEGACY_TASK + '"');
    RunHidden(SysExe('schtasks.exe'), '/Change /TN ' + Q(LEGACY_TASK) + ' /DISABLE', '');
    RunHidden(SysExe('schtasks.exe'), '/End /TN ' + Q(LEGACY_TASK), '');
  end;
  if PortOwnedByAtlas and (PortOwnerPid <> '') then
  begin
    LogInfo('S03', 'Stopping the legacy ATLAS API process (PID ' + PortOwnerPid + ')');
    RunHidden(SysExe('taskkill.exe'), '/PID ' + PortOwnerPid + ' /T /F', '');
    Sleep(2000);
  end;
end;

procedure RestoreLegacy;
begin
  if (Mode <> 'adopt') or not LegacyTask then Exit;
  LogWarn('S12', '', 'Installation failed: re-enabling the previous scheduled task so the old deployment keeps running');
  RunHidden(ExpandConstant('{app}\bin\') + SERVICE_API + '.exe', 'stop', '');
  RunHidden(SysExe('schtasks.exe'), '/Change /TN ' + Q(LEGACY_TASK) + ' /ENABLE', '');
  RunHidden(SysExe('schtasks.exe'), '/Run /TN ' + Q(LEGACY_TASK), '');
end;

procedure StopAtlasPortOwner;
begin
  // Our own prior instance only — never kill a foreign PID (foreign fails the port page).
  if PortOwnedByAtlas and (PortOwnerPid <> '') then
  begin
    LogInfo('S03', 'Stopping our ATLAS process holding the port (PID ' + PortOwnerPid + ')');
    RunHidden(SysExe('taskkill.exe'), '/PID ' + PortOwnerPid + ' /T /F', '');
    Sleep(2000);
  end;
end;

procedure StepStop;
begin
  Status('Stopping ATLAS services...');
  StopService(SERVICE_API);
  StopService(SERVICE_WA);
  StopService(SERVICE_AI);
  StopAtlasPortOwner;
  if Mode = 'adopt' then StopLegacy;
end;

// ------------------------------------------------------------------ S04 files

procedure StepCleanupOrphans;
var
  KV: TStringList;
  Args: String;
begin
  // Upgrade/repair/adopt on any machine: remove stale program files not in the new
  // manifest. Never touches DataDir (probe refuses paths that look like data).
  if StepFailed then Exit;
  if not IsUpgradeLike and (Mode <> 'adopt') then Exit;
  Status('Removing old program files (user data kept)...');
  KV := TStringList.Create;
  try
    Args := 'cleanup-orphans ' + Q(ExpandConstant('{app}'));
    if WantWhatsApp then Args := Args + ' --keep evolution-api,docker';
    if RunProbe(Args, KV) <> 0 then
      LogWarn('S04', KVGet(KV, 'code'), 'Orphan cleanup: ' + KVGet(KV, 'message'))
    else
      LogInfo('S04', KVGet(KV, 'message') + ' deleted=' + KVGet(KV, 'deleted_count')
        + ' sample=' + KVGet(KV, 'deleted'));
  finally
    KV.Free;
  end;
end;

procedure StepVerifyFiles;
var
  KV: TStringList;
begin
  if StepFailed then Exit;
  Status('Cleaning stale program files, then verifying...');
  StepCleanupOrphans;
  KV := TStringList.Create;
  try
    if RunProbe('verify-manifest ' + Q(ExpandConstant('{app}')), KV) <> 0 then
      FailStep('S04', 'E203', 'Installed files do not match the manifest: ' + KVGet(KV, 'message'), 0, '')
    else
      LogInfo('S04', 'All installed files match install-manifest.json');
  finally
    KV.Free;
  end;
  ForceDirectories(ExpandConstant('{app}\setup'));
  CopyFile(ExpandConstant('{srcexe}'), ExpandConstant('{app}\setup\ATLAS-HCM-Setup.exe'), False);
end;

// ------------------------------------------------------------------ S05 config

procedure CopyLegacyData(const Name: String);
var
  Src: String;
begin
  Src := AddBackslash(LEGACY_DIR) + 'var\' + Name;
  if not DirExists(Src) then Exit;
  LogInfo('S05', 'Copying ' + Src + ' to the data folder (originals are kept)');
  // robocopy: exit codes below 8 mean success.
  if RunHidden(SysExe('robocopy.exe'), Q(Src) + ' ' + Q(AddBackslash(DataDir) + Name) + ' /E /XO /R:1 /W:1 /NP /NFL /NDL', '') >= 8 then
    LogWarn('S05', 'E201', 'Some files could not be copied from ' + Src);
end;

procedure StepConfig;
var
  Answers, Args: String;
begin
  if StepFailed then Exit;
  Status('Writing settings...');
  ForceDirectories(AddBackslash(DataDir) + 'config');
  ForceDirectories(AddBackslash(DataDir) + 'attachments');
  ForceDirectories(AddBackslash(DataDir) + 'documents');
  ForceDirectories(AddBackslash(DataDir) + 'backups');
  if (Mode = 'adopt') and not FileExists(EnvFile) then
  begin
    LogInfo('S05', 'Importing settings from ' + LegacyEnv);
    CopyFile(LegacyEnv, EnvFile, True);
    CopyLegacyData('attachments');
    CopyLegacyData('documents');
  end;
  Answers := WriteSecretFile('answers.json', BuildAnswers);
  Args := 'write-config --answers ' + Q(Answers) + ' --env ' + Q(EnvFile) + ' --delete-answers';
  if AnswersFile <> '' then Args := Args + ' --base-answers ' + Q(AnswersFile);
  if SetupStep('S05', 'Writing settings', Args) then
  begin
    Icacls(Q(AddBackslash(DataDir) + 'config') + ' /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F');
    // A failure after this point is resumed as a repair that keeps these choices.
    SetState('Version', '{#AppVersion}');
    SetState('DataDir', DataDir);
    SetState('ApiPort', ApiPortValue);
    SetState('BindAddress', BindAddress);
  end;
  DeleteFile(Answers);
end;

// NT SERVICE\<name> only resolves once the service is registered, so this runs in S07.
function GrantServiceAccess(const Step, Path, Service, Rights: String): Boolean;
var
  Code: Integer;
begin
  Code := Icacls(Q(Path) + ' /grant ' + Q(ServiceAccount(Service) + ':' + Rights));
  Result := Code = 0;
  if Result then
    LogInfo(Step, ServiceAccount(Service) + ' granted ' + Rights + ' on ' + Path)
  else
    FailStep(Step, 'E406', 'Could not give ' + ServiceAccount(Service) + ' access to ' + Path + ' (icacls exit ' + IntToStr(Code) + ')', Code, '');
end;

// ------------------------------------------------------------------ S06 database

procedure StepDatabase;
begin
  if StepFailed then Exit;
  if HasExistingConfig or (DbState = 'atlas') then
    SetupStep('S06', 'Backing up the database (COPY_ONLY)', 'backup --env ' + Q(EnvFile) + ' --label pre-{#AppVersion}-' + RunId);
  SetupStep('S06', 'Creating or upgrading the database', 'provision --env ' + Q(EnvFile) + ' --recovery SIMPLE');
  if Mode = 'clean' then
    SetupStep('S06', 'Removing the one-time administrator password from settings', 'retire-bootstrap --env ' + Q(EnvFile));
end;

// ------------------------------------------------------------------ S07 service

function WriteServiceXml(const Service: String): Boolean;
var
  S: AnsiString;
  Text: String;
begin
  Result := LoadStringFromFile(ExpandConstant('{app}\bin\service\') + Service + '.xml.tpl', S);
  if not Result then Exit;
  Text := String(S);
  StringChangeEx(Text, '@APP@', ExpandConstant('{app}'), True);
  StringChangeEx(Text, '@DATA@', RemoveBackslashUnlessRoot(DataDir), True);
  StringChangeEx(Text, '@NODE@', NodeExe, True);
  StringChangeEx(Text, '@EVO@', ExpandConstant('{app}\evolution-api'), True);
  Result := SaveStringToFile(ExpandConstant('{app}\bin\') + Service + '.xml', Text, False);
end;

function RegisterService(const Step, Service: String): Boolean;
var
  Exe: String;
  Code: Integer;
begin
  Result := False;
  Exe := ExpandConstant('{app}\bin\') + Service + '.exe';
  if Service <> SERVICE_API then
    CopyFile(ExpandConstant('{app}\bin\') + SERVICE_API + '.exe', Exe, False);
  if not WriteServiceXml(Service) then
  begin
    FailStep(Step, 'E401', 'Service template for ' + Service + ' is missing', 0, '');
    Exit;
  end;
  if ServiceExists(Service) then
  begin
    RunHidden(Exe, 'stop', '');
    RunHidden(Exe, 'uninstall', '');
    Sleep(1500);
  end;
  Code := RunHidden(Exe, 'install', '');
  if Code <> 0 then
  begin
    FailStep(Step, 'E401', 'Could not register service ' + Service, Code, '');
    Exit;
  end;
  // Virtual account: no password, its own SID, rights only where granted below.
  Code := RunHidden(SysExe('sc.exe'), 'config ' + Service + ' obj= ' + Q(ServiceAccount(Service)), '');
  if Code <> 0 then LogWarn(Step, 'E401', 'Could not switch ' + Service + ' to its virtual account (exit ' + IntToStr(Code) + ')');
  LogInfo(Step, 'Service ' + Service + ' registered as ' + ServiceAccount(Service));
  Result := True;
end;

function IsLocalSqlServer: Boolean;
var
  H: String;
begin
  H := Lowercase(Trim(DbServer.Text));
  Result := (H = '127.0.0.1') or (H = 'localhost') or (H = '.') or (H = '(local)') or (H = '::1')
    or (H = Lowercase(GetComputerNameString));
end;

procedure StepService;
var
  Login: String;
begin
  if StepFailed then Exit;
  Status('Registering the ATLAS service...');
  ForceDirectories(AddBackslash(DataDir) + 'logs\service');
  if not RegisterService('S07', SERVICE_API) then Exit;
  if not GrantServiceAccess('S07', RemoveBackslashUnlessRoot(DataDir), SERVICE_API, '(OI)(CI)M') then Exit;
  if not GrantServiceAccess('S07', AddBackslash(DataDir) + 'config', SERVICE_API, '(OI)(CI)R') then Exit;
  if HasExistingConfig or IsLocalSqlServer then
    Login := ServiceAccount(SERVICE_API)
  else
    Login := GetEnv('USERDOMAIN') + '\' + GetComputerNameString + '$';
  SetupStep('S07', 'Granting the service its SQL Server login', 'grant-login --env ' + Q(EnvFile) + ' --login ' + Q(Login));
end;

// ------------------------------------------------------------------ S08 firewall

procedure StepFirewall;
begin
  if StepFailed then Exit;
  if (PreviousPort <> '') and (PreviousPort <> ApiPortValue) then
    RunHidden(SysExe('netsh.exe'), 'advfirewall firewall delete rule name=' + Q('ATLAS HCM (TCP ' + PreviousPort + ')'), '');
  RunHidden(SysExe('netsh.exe'), 'advfirewall firewall delete rule name=' + Q('ATLAS HCM (TCP ' + ApiPortValue + ')'), '');
  if not ApiFirewall.Checked then Exit;
  Status('Opening Windows Firewall...');
  if RunHidden(SysExe('netsh.exe'), 'advfirewall firewall add rule name=' + Q('ATLAS HCM (TCP ' + ApiPortValue + ')') +
    ' dir=in action=allow protocol=TCP localport=' + ApiPortValue + ' profile=domain,private', '') = 0 then
    LogInfo('S08', 'Firewall rule added for TCP ' + ApiPortValue + ' (Domain, Private)')
  else
    LogWarn('S08', '', 'Could not add the firewall rule; add it manually if users cannot connect');
end;

// ------------------------------------------------------------------ S09 start + health

procedure StepStart;
var
  Code: Integer;
begin
  if StepFailed then Exit;
  Status('Starting ATLAS HCM...');
  Code := RunHidden(ExpandConstant('{app}\bin\') + SERVICE_API + '.exe', 'start', '');
  if Code <> 0 then
  begin
    FailStep('S09', 'E402', 'The ATLAS service did not start; see ' + AddBackslash(DataDir) + 'logs\service', Code, '');
    Exit;
  end;
  SetupStep('S09', 'Waiting for ATLAS HCM to answer', 'health --port ' + ApiPortValue + ' --timeout 150');
end;

// ------------------------------------------------------------------ S10 state

procedure StepState;
begin
  if StepFailed then Exit;
  SetState('Version', '{#AppVersion}');
  SetState('InstallDir', ExpandConstant('{app}'));
  SetState('DataDir', DataDir);
  SetState('ApiPort', ApiPortValue);
  SetState('BindAddress', BindAddress);
  SetState('LastRunId', RunId);
  SetState('LastStep', 'S10');
  SetState('LastError', '');
  SetState('State', 'Installed');
  LogInfo('S10', 'Installation state recorded');
end;

// ------------------------------------------------------------------ S13 WhatsApp, S14 AI

procedure ComponentWarn(const Step, Code, Message: String);
begin
  LogError(Step, Code, Message, 0, '');
  ComponentWarnings := ComponentWarnings + '- ' + Message + #13#10;
end;

procedure StepWhatsAppDocker;
var
  ComposeDir, StartScript: String;
  Port: Integer;
begin
  Status('Setting up WhatsApp via Docker Compose (opt-in /WAMODE=docker)...');
  ComposeDir := ExpandConstant('{app}\docker\evolution');
  Port := StrToIntDef(OptionsPage.Values[0], 8080);
  ForceDirectories(ComposeDir);
  ForceDirectories(AddBackslash(DataDir) + 'logs\whatsapp');
  if RunSetup('S13', 'whatsapp-docker --env ' + Q(EnvFile) + ' --compose-dir ' + Q(ComposeDir) +
    ' --port ' + IntToStr(Port)) <> 0 then
  begin
    ComponentWarn('S13', 'E433',
      'WhatsApp Docker stack failed; ATLAS works without it. Open Docker Desktop, finish WSL if asked, reboot if needed, then Repair.');
    Exit;
  end;
  StartScript := ExpandConstant('{app}\bin\companion\Start-Atlas-Evolution-Docker.ps1');
  if FileExists(StartScript) then
    LogInfo('S13', 'Docker Evolution start script: ' + StartScript);
  LogInfo('S13', 'WhatsApp Docker stack started on port ' + IntToStr(Port) + ' (AIRFARE_EVOLUTION_BASE_URL updated)');
end;

procedure StepWhatsAppNative;
var
  Answers, Evo: String;
begin
  Status('Setting up the WhatsApp gateway (native Node)...');
  Evo := ExpandConstant('{app}\evolution-api');
  if not FileExists(AddBackslash(Evo) + '.env') then
  begin
    Answers := WriteSecretFile('whatsapp.json', '{"whatsapp":{"port":' + IntToStr(StrToIntDef(OptionsPage.Values[0], 8080)) +
      ',"pg_port":' + IntToStr(StrToIntDef(OptionsPage.Values[1], 5432)) + ',"pg_superpassword":"' + JsonEsc(PgPassword) +
      '","pg_bin":"' + JsonEsc(PgBin) + '"}}');
    if RunSetup('S13', 'whatsapp --answers ' + Q(Answers) + ' --env ' + Q(EnvFile) + ' --evo-dir ' + Q(Evo) +
      ' --node ' + Q(NodeExe) + ' --pg-bin ' + Q(PgBin) + ' --delete-answers') <> 0 then
    begin
      DeleteFile(Answers);
      ComponentWarn('S13', 'E413', 'WhatsApp gateway database setup failed; ATLAS works without it. Run Repair later.');
      Exit;
    end;
    DeleteFile(Answers);
  end;
  ForceDirectories(AddBackslash(Evo) + 'instances');
  ForceDirectories(AddBackslash(DataDir) + 'logs\whatsapp');
  if not RegisterService('S13', SERVICE_WA) then Exit;
  Icacls(Q(AddBackslash(Evo) + 'instances') + ' /grant ' + Q(ServiceAccount(SERVICE_WA) + ':(OI)(CI)M'));
  Icacls(Q(AddBackslash(DataDir) + 'logs\whatsapp') + ' /grant ' + Q(ServiceAccount(SERVICE_WA) + ':(OI)(CI)M'));
  Icacls(Q(AddBackslash(Evo) + '.env') + ' /inheritance:r /grant:r *S-1-5-18:F *S-1-5-32-544:F ' + Q(ServiceAccount(SERVICE_WA) + ':R'));
  if RunHidden(ExpandConstant('{app}\bin\') + SERVICE_WA + '.exe', 'start', '') <> 0 then
    ComponentWarn('S13', 'E410', 'The WhatsApp gateway service did not start; see ' + AddBackslash(DataDir) + 'logs\whatsapp')
  else
    LogInfo('S13', 'WhatsApp gateway started');
end;

procedure StepWhatsApp;
begin
  if StepFailed or not WizardIsComponentSelected('whatsapp') then Exit;
  if WhatsAppRunning then
  begin
    LogInfo('S13', 'A WhatsApp gateway already answers on its port; it is kept as is');
    Exit;
  end;
  if WhatsAppModeDocker then
    StepWhatsAppDocker
  else
    StepWhatsAppNative;
end;

procedure StepAI;
var
  Models: String;
  Attempt, Code: Integer;
begin
  if StepFailed or not WizardIsComponentSelected('ai') then Exit;
  Status('Setting up local AI...');
  if not OllamaRunning then
  begin
    ForceDirectories(AddBackslash(DataDir) + 'ai\models');
    ForceDirectories(AddBackslash(DataDir) + 'logs\ai');
    if not RegisterService('S14', SERVICE_AI) then Exit;
    Icacls(Q(AddBackslash(DataDir) + 'ai') + ' /grant ' + Q(ServiceAccount(SERVICE_AI) + ':(OI)(CI)M'));
    Icacls(Q(AddBackslash(DataDir) + 'logs\ai') + ' /grant ' + Q(ServiceAccount(SERVICE_AI) + ':(OI)(CI)M'));
    if RunHidden(ExpandConstant('{app}\bin\') + SERVICE_AI + '.exe', 'start', '') <> 0 then
    begin
      ComponentWarn('S14', 'E420', 'The local AI service did not start; see ' + AddBackslash(DataDir) + 'logs\ai');
      Exit;
    end;
  end;
  Models := Trim(OptionsPage.Values[3]) + ',' + Trim(OptionsPage.Values[4]);
  Status('Downloading AI models (this can take several minutes)...');
  for Attempt := 1 to 3 do
  begin
    Code := RunSetup('S14', 'ai-models --base-url http://127.0.0.1:11434 --models ' + Q(Models));
    if Code = 0 then Exit;
    Sleep(5000);
  end;
  ComponentWarn('S14', 'E421', 'AI models did not finish downloading; ATLAS works without them. Run Repair later.');
end;

// ------------------------------------------------------------------ S15 diagnose

function ComponentList: String;
begin
  Result := '';
  if WizardIsComponentSelected('whatsapp') then Result := 'whatsapp';
  if WizardIsComponentSelected('ai') then
  begin
    if Result <> '' then Result := Result + ',';
    Result := Result + 'ai';
  end;
end;

function RunDiagnose(const Step: String): String;
var
  OutDir: String;
  Lines: TArrayOfString;
  I, P: Integer;
begin
  Result := '';
  OutDir := AddBackslash(LogDir) + 'repair';
  RunSetup(Step, 'diagnose --install-dir ' + Q(ExpandConstant('{app}')) + ' --data-dir ' + Q(RemoveBackslashUnlessRoot(DataDir)) +
    ' --components ' + Q(ComponentList) + ' --out ' + Q(OutDir));
  if not LoadStringsFromFile(AddBackslash(OutDir) + 'repair-plan.txt', Lines) then Exit;
  for I := 0 to GetArrayLength(Lines) - 1 do
    if Trim(Lines[I]) <> '' then
    begin
      // action|codes|description
      P := Pos('|', Lines[I]);
      Result := Result + '- ' + Copy(Lines[I], P + 1, MaxInt) + #13#10;
    end;
end;

// ------------------------------------------------------------------ pipeline

procedure RunPostInstall;
begin
  if Mode = 'repair' then
    LogInfo('S15', 'Repair: problems before repair:' + #13#10 + RunDiagnose('S15'));
  StepVerifyFiles;
  StepConfig;
  StepDatabase;
  StepService;
  StepFirewall;
  StepStart;
  StepState;
  if StepFailed then
    RestoreLegacy
  else
  begin
    StepWhatsApp;
    StepAI;
  end;
  RepairSummary := RunDiagnose('S15');
  if StepFailed then
    LogError('S15', FailedCode, 'INSTALL INCOMPLETE at ' + FailedStep, CustomExitCode, '')
  else if RepairSummary = '' then
    LogInfo('S15', 'REPAIR OK - every check passed')
  else
    LogWarn('S15', '', 'Remaining problems:' + #13#10 + RepairSummary);
  CopyFile(ExpandConstant('{log}'), AddBackslash(LogDir) + 'setup-' + RunId + '.log', False);
end;
