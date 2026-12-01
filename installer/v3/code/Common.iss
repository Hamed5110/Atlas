// Shared state, logging (install_repair.log + .jsonl), process helpers and the probe wrapper.

const
  SERVICE_API = 'AtlasHcmApi';
  SERVICE_WA = 'AtlasWhatsApp';
  SERVICE_AI = 'AtlasOllama';
  STATE_KEY = 'SOFTWARE\ATLAS HCM';
  LEGACY_DIR = 'C:\HCM Airfare';
  LEGACY_TASK = 'HCM Airfare API 3389';

var
  RunId: String;
  Mode: String;              // clean | upgrade | repair | adopt | blocked
  DataDir: String;
  LogDir: String;
  EarlyLog: TStringList;
  DryRun: Boolean;
  RepairRequested: Boolean;
  StepFailed: Boolean;
  FailedStep: String;
  FailedCode: String;
  CustomExitCode: Integer;
  RebootNeeded: Boolean;
  ProbeExe: String;
  PreviousVersion: String;
  PreviousPort: String;

function WantWhatsApp: Boolean;
begin
#if IncludeWhatsApp
  Result := WizardIsComponentSelected('whatsapp');
#else
  Result := False;
#endif
end;

{ Default /WAMODE=native = host Node.js + PostgreSQL + WinSW AtlasWhatsApp
  (official Evolution NVM path; no Docker Desktop).
  Opt-in /WAMODE=docker|compose for Docker Desktop + Evolution Compose. }
function WhatsAppModeDocker: Boolean;
var
  ModeValue: String;
begin
  ModeValue := Lowercase(Trim(ExpandConstant('{param:WAMODE|native}')));
  Result := WantWhatsApp and ((ModeValue = 'docker') or (ModeValue = 'compose'));
end;

function WhatsAppModeNative: Boolean;
begin
  Result := WantWhatsApp and not WhatsAppModeDocker;
end;

function JsonEsc(const S: String): String;
var
  I: Integer;
  C: Char;
begin
  Result := '';
  for I := 1 to Length(S) do
  begin
    C := S[I];
    if C = '"' then Result := Result + '\"'
    else if C = '\' then Result := Result + '\\'
    else if C = Chr(13) then Result := Result + '\r'
    else if C = Chr(10) then Result := Result + '\n'
    else if Ord(C) < 32 then Result := Result + ' '
    else Result := Result + C;
  end;
end;

function NowIso: String;
begin
  Result := GetDateTimeString('yyyy-mm-dd"T"hh:nn:ss.zzz', '-', ':');
end;

procedure AppendLine(const FileName, Line: String);
begin
  SaveStringToFile(FileName, Line + #13#10, True);
end;

procedure WriteEvent(const Level, Step, Code, Message: String; ExitCode: Integer; const SubLog: String);
var
  Human, Json, CodeText: String;
begin
  CodeText := Code;
  if CodeText = '' then CodeText := '-';
  Human := NowIso + ' | ' + Level + ' | run=' + RunId + ' | ' + Step + ' | ' + CodeText + ' | ' + Message;
  if ExitCode <> 0 then Human := Human + ' | exit=' + IntToStr(ExitCode);
  if SubLog <> '' then Human := Human + ' | log=' + SubLog;
  Json := '{"ts":"' + NowIso + '","run_id":"' + RunId + '","version":"{#AppVersion}","mode":"' + Mode +
    '","step":"' + JsonEsc(Step) + '","level":"' + Level + '","code":"' + JsonEsc(Code) +
    '","message":"' + JsonEsc(Message) + '","exit_code":' + IntToStr(ExitCode) +
    ',"sublog":"' + JsonEsc(SubLog) + '","source":"setup"}';
  Log(Human);
  if LogDir = '' then
  begin
    EarlyLog.Add(Human + #1 + Json);
    Exit;
  end;
  AppendLine(AddBackslash(LogDir) + 'install_repair.log', Human);
  AppendLine(AddBackslash(LogDir) + 'install_repair.jsonl', Json);
end;

procedure LogInfo(const Step, Message: String);
begin
  WriteEvent('INFO', Step, '', Message, 0, '');
end;

procedure LogWarn(const Step, Code, Message: String);
begin
  WriteEvent('WARN', Step, Code, Message, 0, '');
end;

procedure LogError(const Step, Code, Message: String; ExitCode: Integer; const SubLog: String);
begin
  WriteEvent('ERROR', Step, Code, Message, ExitCode, SubLog);
end;

procedure OpenLogDir(const Dir: String);
var
  I, P: Integer;
  Line: String;
begin
  ForceDirectories(Dir);
  LogDir := Dir;
  for I := 0 to EarlyLog.Count - 1 do
  begin
    Line := EarlyLog[I];
    P := Pos(#1, Line);
    AppendLine(AddBackslash(LogDir) + 'install_repair.log', Copy(Line, 1, P - 1));
    AppendLine(AddBackslash(LogDir) + 'install_repair.jsonl', Copy(Line, P + 1, Length(Line)));
  end;
  EarlyLog.Clear;
end;

function Q(const S: String): String;
begin
  Result := '"' + S + '"';
end;

function RunHidden(const Exe, Params, WorkDir: String): Integer;
begin
  if not Exec(Exe, Params, WorkDir, SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
end;

function RunCmd(const Params: String): Integer;
begin
  Result := RunHidden(ExpandConstant('{cmd}'), '/C ' + Params, '');
end;

function SysExe(const Name: String): String;
begin
  Result := ExpandConstant('{sys}\') + Name;
end;

function IsCodeIn(Code: Integer; const List: String): Boolean;
begin
  Result := Pos(',' + IntToStr(Code) + ',', ',' + List + ',') > 0;
end;

function KVGet(KV: TStringList; const Key: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 0 to KV.Count - 1 do
    if Copy(KV[I], 1, Length(Key) + 1) = Key + '=' then
    begin
      Result := Copy(KV[I], Length(Key) + 2, MaxInt);
      Exit;
    end;
end;

// Runs AtlasProbe with --out and loads the key=value result. Returns the exit code (0 = OK).
function RunProbe(const Args: String; KV: TStringList): Integer;
var
  OutFile: String;
begin
  OutFile := ExpandConstant('{tmp}\probe-out.txt');
  DeleteFile(OutFile);
  Result := RunHidden(ProbeExe, Args + ' --out ' + Q(OutFile), ExpandConstant('{tmp}'));
  KV.Clear;
  if FileExists(OutFile) then KV.LoadFromFile(OutFile);
  if (Result <> 0) and (KVGet(KV, 'code') = '') then
    KV.Add('message=AtlasProbe could not run (exit ' + IntToStr(Result) + ').');
end;

function ProbeMessage(KV: TStringList): String;
begin
  Result := KVGet(KV, 'message');
  if KVGet(KV, 'warning') <> '' then Result := Result + #13#10 + KVGet(KV, 'warning');
end;

function PythonExe: String;
begin
  Result := ExpandConstant('{app}\runtime\python\python.exe');
end;

function EnvFile: String;
begin
  Result := AddBackslash(DataDir) + 'config\.env';
end;

// Runs `python -m airfare_management.setup <Args>`; the module writes its own log lines with the same run id.
function RunSetup(const Step, Args: String): Integer;
var
  Params: String;
begin
  Params := '-m airfare_management.setup --log-dir ' + Q(LogDir) + ' --run-id ' + RunId +
    ' --version {#AppVersion} --mode ' + Mode + ' --step ' + Step + ' ' + Args;
  Result := RunHidden(PythonExe, Params, ExpandConstant('{app}\app'));
end;

procedure SetState(const Name, Value: String);
begin
  RegWriteStringValue(HKLM, STATE_KEY, Name, Value);
end;

function GetState(const Name, Default: String): String;
begin
  if not RegQueryStringValue(HKLM, STATE_KEY, Name, Result) then Result := Default;
end;

procedure Status(const Text: String);
begin
  WizardForm.StatusLabel.Caption := Text;
  WizardForm.FilenameLabel.Caption := '';
end;

// Records a failed step once; later steps are skipped and the exit code names the first failure.
procedure FailStep(const Step, Code, Message: String; ExitCode: Integer; const SubLog: String);
begin
  LogError(Step, Code, Message, ExitCode, SubLog);
  if not StepFailed then
  begin
    StepFailed := True;
    FailedStep := Step;
    FailedCode := Code;
    CustomExitCode := 100 + StrToIntDef(Copy(Step, 2, 2), 0);
    SetState('State', 'Failed');
    SetState('LastStep', Step);
    SetState('LastError', Code + ' ' + Message);
  end;
end;

function SetupCode(ExitCode: Integer): String;
begin
  if (ExitCode >= 100) and (ExitCode <= 599) then Result := 'E' + IntToStr(ExitCode) else Result := 'E599';
end;

// Wraps a setup-module call: logs start/end, maps the exit code to the error catalog.
function SetupStep(const Step, Title, Args: String): Boolean;
var
  Code: Integer;
begin
  Result := False;
  if StepFailed then Exit;
  Status(Title + '...');
  LogInfo(Step, Title + ' started');
  SetState('LastStep', Step);
  Code := RunSetup(Step, Args);
  if Code = 0 then
  begin
    LogInfo(Step, Title + ' finished');
    Result := True;
  end
  else
    FailStep(Step, SetupCode(Code), Title + ' failed; details above in this log', Code, '');
end;
