// Dependency detection, download (online or prereqs\ folder), verification and silent install.

type
  TDep = record
    Id, Name, Component, Url, FileName, Sha256, Signer, Args, OkExit, InnerFile, InnerSigner: String;
    Needed, Ready: Boolean;
    LocalPath: String;
  end;

var
  Deps: array of TDep;
  DownloadPage: TDownloadWizardPage;
  DownloadShowing: Boolean;
  PgBin: String;
  NodeExe: String;
  OllamaRunning: Boolean;
  WhatsAppRunning: Boolean;
  SqlInstallChosen: Boolean;

const
  SQL_INSTANCES_KEY = 'SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL';

procedure AddDep(const Id, Name, Component, Url, FileName, Sha256, Signer, Args, OkExit, InnerFile, InnerSigner: String);
var
  N: Integer;
begin
  N := GetArrayLength(Deps);
  SetArrayLength(Deps, N + 1);
  Deps[N].Id := Id;
  Deps[N].Name := Name;
  Deps[N].Component := Component;
  Deps[N].Url := Url;
  Deps[N].FileName := FileName;
  Deps[N].Sha256 := Sha256;
  Deps[N].Signer := Signer;
  Deps[N].Args := Args;
  Deps[N].OkExit := OkExit;
  Deps[N].InnerFile := InnerFile;
  Deps[N].InnerSigner := InnerSigner;
end;

#include AddBackslash(SourcePath) + "code\deps.iss"

function DotNetOk: Boolean;
var
  Release: Cardinal;
begin
  // AtlasProbe targets CLR 4; 4.7.2 (461808) ships with Windows Server 2019 and Windows 10 1809.
  Result := RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Release)
    and (Release >= 461808);
end;

function VcRedistPresent: Boolean;
var
  Installed, Minor: Cardinal;
begin
  Result := RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed)
    and (Installed = 1)
    and RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Minor', Minor)
    and (Minor >= 30);
end;

function Odbc18Present: Boolean;
begin
  Result := RegKeyExists(HKLM, 'SOFTWARE\ODBC\ODBCINST.INI\ODBC Driver 18 for SQL Server');
end;

function BrowserPresent: Boolean;
begin
  Result := FileExists(ExpandConstant('{commonpf64}\Google\Chrome\Application\chrome.exe'))
    or FileExists(ExpandConstant('{commonpf32}\Google\Chrome\Application\chrome.exe'))
    or FileExists(ExpandConstant('{commonpf64}\Microsoft\Edge\Application\msedge.exe'))
    or FileExists(ExpandConstant('{commonpf32}\Microsoft\Edge\Application\msedge.exe'));
end;

function FindPgBin: String;
var
  V: Integer;
begin
  Result := '';
  for V := 18 downto 15 do
    if FileExists(ExpandConstant('{commonpf64}\PostgreSQL\') + IntToStr(V) + '\bin\psql.exe') then
    begin
      Result := ExpandConstant('{commonpf64}\PostgreSQL\') + IntToStr(V) + '\bin';
      Exit;
    end;
end;

function NodePresent: Boolean;
var
  Ms, Ls: Cardinal;
begin
  NodeExe := ExpandConstant('{commonpf64}\nodejs\node.exe');
  Result := GetVersionNumbers(NodeExe, Ms, Ls) and ((Ms shr 16) >= 20);
end;

function LocalSqlInstances: String;
var
  Names: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if RegGetValueNames(HKLM64, SQL_INSTANCES_KEY, Names) then
    for I := 0 to GetArrayLength(Names) - 1 do
    begin
      if Result <> '' then Result := Result + ', ';
      Result := Result + Names[I];
    end;
end;

function DefaultSqlInstancePresent: Boolean;
begin
  Result := RegValueExists(HKLM64, SQL_INSTANCES_KEY, 'MSSQLSERVER');
end;

function PortAnswered(Port: Integer): Boolean;
var
  KV: TStringList;
begin
  KV := TStringList.Create;
  try
    Result := (RunProbe('port ' + IntToStr(Port), KV) = 501) or (KVGet(KV, 'owner_pid') <> '');
  finally
    KV.Free;
  end;
end;

function DockerPresent: Boolean;
begin
  Result := FileExists(ExpandConstant('{commonpf64}\Docker\Docker\Docker Desktop.exe'))
    or FileExists(ExpandConstant('{commonpf64}\Docker\Docker\resources\bin\docker.exe'))
    or FileExists(ExpandConstant('{localappdata}\Programs\DockerDesktop\Docker Desktop.exe'));
end;

function DepPresent(const Id: String): Boolean;
begin
  if Id = 'vcredist' then Result := VcRedistPresent
  else if Id = 'odbc18' then Result := Odbc18Present
  else if Id = 'sqlexpress' then Result := (not SqlInstallChosen) or DefaultSqlInstancePresent
  else if Id = 'edge' then Result := BrowserPresent
  else if Id = 'docker' then
    Result := DockerPresent or (not WhatsAppModeDocker)
  else if Id = 'node' then
    Result := NodePresent or WhatsAppRunning or WhatsAppModeDocker
  else if Id = 'postgresql' then
    Result := (PgBin <> '') or WhatsAppRunning or WhatsAppModeDocker
  else if Id = 'ollama' then Result := OllamaRunning or FileExists(AddBackslash(WizardDirValue) + 'ollama\ollama.exe')
  else Result := True;
end;

function ComponentWanted(const Component: String): Boolean;
begin
  if Component = 'core' then Result := True
  else if Component = 'whatsapp' then Result := WantWhatsApp
  else Result := WizardIsComponentSelected(Component);
end;

// Called when the component choice is final (wpReady).
procedure EvaluateDeps;
var
  I: Integer;
begin
  PgBin := FindPgBin;
  for I := 0 to GetArrayLength(Deps) - 1 do
  begin
    Deps[I].Needed := ComponentWanted(Deps[I].Component) and not DepPresent(Deps[I].Id);
    Deps[I].Ready := False;
    Deps[I].LocalPath := '';
  end;
end;

function DepSummary: String;
var
  I: Integer;
  State: String;
begin
  Result := '';
  for I := 0 to GetArrayLength(Deps) - 1 do
  begin
    if Deps[I].Id = 'sqlexpress' then
    begin
      if LocalSqlInstances <> '' then State := 'SQL Server found on this computer (' + LocalSqlInstances + ')'
      else if SqlInstallChosen then State := 'no SQL Server found - Setup will install it'
      else State := 'not needed (a SQL Server on another computer is used)';
    end
    else if not ComponentWanted(Deps[I].Component) then State := 'not selected'
    else if DepPresent(Deps[I].Id) then State := 'present'
    else State := 'missing - will be downloaded and installed';
    Result := Result + '  ' + Deps[I].Name + ': ' + State + #13#10;
  end;
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  if DownloadShowing then
    DownloadPage.SetProgress(Progress, ProgressMax);
  Result := True;
end;

function VerifyFile(var D: TDep; const Path: String): String;
var
  KV: TStringList;
  Code: Integer;
begin
  Result := '';
  if (D.Sha256 <> '') and (Lowercase(GetSHA256OfFile(Path)) <> Lowercase(D.Sha256)) then
  begin
    Result := 'E102 SHA-256 mismatch for ' + D.FileName;
    Exit;
  end;
  if D.Signer = '' then Exit;
  KV := TStringList.Create;
  try
    Code := RunProbe('verify-signature ' + Q(Path) + ' --subject ' + Q(D.Signer), KV);
    if Code <> 0 then Result := 'E102 ' + ProbeMessage(KV);
  finally
    KV.Free;
  end;
end;

// Uses prereqs\<file> next to setup.exe first, then downloads (3 attempts, 2/8/30 s back-off).
function FetchDep(var D: TDep): String;
var
  Offline, Target: String;
  Attempt: Integer;
begin
  Result := '';
  Target := ExpandConstant('{tmp}\') + D.FileName;
  Offline := ExpandConstant('{src}\prereqs\') + D.FileName;
  if FileExists(Offline) then
  begin
    LogInfo('S02', 'Using offline copy ' + Offline);
    if CopyFile(Offline, Target, False) then
    begin
      Result := VerifyFile(D, Target);
      if Result = '' then begin D.LocalPath := Target; Exit; end;
      LogWarn('S02', 'E102', Result + ' (offline copy ignored)');
      DeleteFile(Target);
    end;
  end;
  for Attempt := 1 to 3 do
  begin
    try
      LogInfo('S02', 'Downloading ' + D.Url + ' (attempt ' + IntToStr(Attempt) + ')');
      DownloadTemporaryFile(D.Url, D.FileName, '', @OnDownloadProgress);
      Result := VerifyFile(D, Target);
      if Result = '' then
      begin
        D.LocalPath := Target;
        LogInfo('S02', 'Verified ' + D.FileName);
        Exit;
      end;
      DeleteFile(Target);
      LogWarn('S02', 'E102', Result);
    except
      Result := 'E101 ' + GetExceptionMessage;
      LogWarn('S02', 'E101', D.FileName + ': ' + GetExceptionMessage);
    end;
    case Attempt of
      1: Sleep(2000);
      2: Sleep(8000);
    end;
  end;
  if Result = '' then Result := 'E101 download failed';
  Result := Result + #13#10 + 'Download it manually from ' + D.Url + ' into a "prereqs" folder next to Setup and run Setup again.';
end;

// Interactive path: show Inno's download page for everything missing (wpReady -> Next).
function DownloadMissingDeps: Boolean;
var
  I: Integer;
  Err: String;
begin
  Result := True;
  DownloadPage.Clear;
  DownloadPage.Show;
  DownloadShowing := True;
  try
    for I := 0 to GetArrayLength(Deps) - 1 do
      if Deps[I].Needed and not Deps[I].Ready then
      begin
        DownloadPage.SetText('Preparing ' + Deps[I].Name, Deps[I].Url);
        Err := FetchDep(Deps[I]);
        if Err <> '' then
        begin
          LogError('S02', Copy(Err, 1, 4), Deps[I].Name + ': ' + Err, 0, '');
          SuppressibleMsgBox(Deps[I].Name + ':' + #13#10 + Err, mbError, MB_OK, IDOK);
          Result := False;
          Exit;
        end;
        Deps[I].Ready := True;
      end;
  finally
    DownloadShowing := False;
    DownloadPage.Hide;
  end;
end;

function DepArgs(const D: TDep; const SubLog, Secret: String): String;
begin
  Result := D.Args;
  StringChangeEx(Result, '{file}', D.LocalPath, True);
  StringChangeEx(Result, '{log}', SubLog, True);
  StringChangeEx(Result, '{secret}', Secret, True);
end;

function WaitForMsiMutex: Boolean;
var
  I, Code: Integer;
begin
  // 1618: another MSI is running. Poll for up to 5 minutes.
  Result := False;
  for I := 1 to 30 do
  begin
    Code := RunHidden(SysExe('reg.exe'), 'query HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\InProgress', '');
    if Code <> 0 then begin Result := True; Exit; end;
    Sleep(10000);
  end;
end;

function InstallZip(const D: TDep): String;
var
  Dest: String;
  KV: TStringList;
begin
  Result := '';
  Dest := ExpandConstant('{app}\ollama');
  ForceDirectories(Dest);
  if RunHidden(SysExe('tar.exe'), '-xf ' + Q(D.LocalPath) + ' -C ' + Q(Dest), '') <> 0 then
  begin
    Result := 'E103 Could not extract ' + D.FileName;
    Exit;
  end;
  if D.InnerSigner <> '' then
  begin
    KV := TStringList.Create;
    try
      if RunProbe('verify-signature ' + Q(AddBackslash(Dest) + D.InnerFile) + ' --subject ' + Q(D.InnerSigner), KV) <> 0 then
      begin
        DelTree(Dest, True, True, True);
        Result := 'E102 ' + ProbeMessage(KV);
      end;
    finally
      KV.Free;
    end;
  end;
end;

// Online installs only have Microsoft's 4 MB bootstrapper; it downloads the real media first.
function InstallSqlExpress(var D: TDep): String;
var
  Media, MediaDir, SetupDir, Params: String;
  Size: Int64;
  Code: Integer;
begin
  Result := '';
  Media := D.LocalPath;
  if FileSize64(Media, Size) and (Size < 100 * 1024 * 1024) then
  begin
    MediaDir := ExpandConstant('{tmp}\sqlmedia');
    LogInfo('S02', 'Downloading SQL Server Express media with the Microsoft bootstrapper');
    Code := RunHidden(Media, '/ACTION=Download /MEDIAPATH=' + Q(MediaDir) + ' /MEDIATYPE=Core /QUIET', ExpandConstant('{tmp}'));
    Media := AddBackslash(MediaDir) + D.FileName;
    if (Code <> 0) or not FileExists(Media) then
    begin
      Result := 'E101 SQL Server Express download failed (exit ' + IntToStr(Code) + '). Put ' + D.FileName +
        ' in the "prereqs" folder next to Setup and run Setup again.';
      Exit;
    end;
    Result := VerifyFile(D, Media);
    if Result <> '' then Exit;
  end;
  SetupDir := ExpandConstant('{tmp}\sqlsetup');
  LogInfo('S02', 'Extracting SQL Server Express');
  if (RunHidden(Media, '/q /x:' + Q(SetupDir), ExpandConstant('{tmp}')) <> 0) or not FileExists(AddBackslash(SetupDir) + 'SETUP.EXE') then
  begin
    Result := 'E103 Could not extract ' + D.FileName;
    Exit;
  end;
  Params := D.Args;
  StringChangeEx(Params, '{admins}', Q(GetEnv('USERDOMAIN') + '\' + GetEnv('USERNAME')) + ' "BUILTIN\Administrators"', True);
  LogInfo('S02', 'Installing ' + D.Name + ' (default instance, TCP 1433, Windows authentication; 5-15 minutes)');
  Code := RunHidden(AddBackslash(SetupDir) + 'SETUP.EXE', Params, SetupDir);
  DelTree(SetupDir, True, True, True);
  if Code = 3010 then RebootNeeded := True;
  if IsCodeIn(Code, D.OkExit) then
    LogInfo('S02', D.Name + ' installed (exit ' + IntToStr(Code) + ')')
  else
    Result := 'E103 SQL Server setup returned ' + IntToStr(Code) + '; see ' +
      ExpandConstant('{commonpf64}') + '\Microsoft SQL Server\170\Setup Bootstrap\Log\Summary.txt';
end;

function InstallDep(var D: TDep; const PgPassword, PgPort: String): String;
var
  SubLog, Secret, Exe, Params: String;
  Code, Attempt: Integer;
begin
  Result := '';
  if D.Id = 'ollama' then
  begin
    Result := InstallZip(D);
    Exit;
  end;
  if D.Id = 'sqlexpress' then
  begin
    Result := InstallSqlExpress(D);
    Exit;
  end;
  SubLog := AddBackslash(LogDir) + D.Id + '-' + RunId + '.log';
  Secret := '';
  if D.Id = 'postgresql' then
  begin
    Secret := ExpandConstant('{tmp}\pg-options.txt');
    SaveStringToFile(Secret, 'superpassword=' + PgPassword + #13#10 + 'serverport=' + PgPort + #13#10, False);
  end;
  if Lowercase(ExtractFileExt(D.LocalPath)) = '.msi' then
  begin
    Exe := SysExe('msiexec.exe');
    Params := DepArgs(D, SubLog, Secret);
  end
  else
  begin
    Exe := D.LocalPath;
    Params := DepArgs(D, SubLog, Secret);
  end;
  for Attempt := 1 to 2 do
  begin
    LogInfo('S02', 'Installing ' + D.Name + ' (attempt ' + IntToStr(Attempt) + ')');
    Code := RunHidden(Exe, Params, ExpandConstant('{tmp}'));
    if (Code = 1618) and WaitForMsiMutex then Continue;
    Break;
  end;
  if Secret <> '' then DeleteFile(Secret);
  if Code = 3010 then RebootNeeded := True;
  if IsCodeIn(Code, D.OkExit) then
    LogInfo('S02', D.Name + ' installed (exit ' + IntToStr(Code) + ')')
  else
    Result := 'E103 ' + D.Name + ' installer returned ' + IntToStr(Code) + '; see ' + SubLog;
  if D.Id = 'postgresql' then PgBin := FindPgBin;
end;
