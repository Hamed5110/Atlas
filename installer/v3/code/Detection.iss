// Install-state detection and routing: clean | upgrade | repair | adopt | blocked.

const
  DRIVE_FIXED = 3;

function GetDriveType(lpRootPathName: String): Cardinal;
  external 'GetDriveTypeW@kernel32.dll stdcall';

var
  LegacyFound: Boolean;
  LegacyEnv: String;
  LegacyTask: Boolean;
  DetectSummary: String;

function ServiceExists(const Name: String): Boolean;
begin
  Result := RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\' + Name);
end;

function DefaultDataDir: String;
begin
  // C: is the system drive; prefer a fixed D: drive when there is one.
  if DirExists('D:\') and (GetDriveType('D:\') = DRIVE_FIXED) then
    Result := 'D:\ATLAS-HCM-Data'
  else
    Result := ExpandConstant('{commonappdata}\ATLAS HCM');
end;

function DiscoverExistingDataDir: String;
begin
  // Other-machine / prior installs: reuse DataDir that already has config (never invent a second one).
  Result := '';
  if FileExists('D:\ATLAS-HCM-Data\config\.env') then
    Result := 'D:\ATLAS-HCM-Data'
  else if FileExists(ExpandConstant('{commonappdata}\ATLAS HCM\config\.env')) then
    Result := ExpandConstant('{commonappdata}\ATLAS HCM')
  else if FileExists(AddBackslash(LEGACY_DIR) + '.env') then
    Result := ''  // adopt will import; DataDir still DefaultDataDir
  else
    Result := '';
end;

function ReadEnvValue(const Path, Key: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if not LoadStringsFromFile(Path, Lines) then Exit;
  for I := 0 to GetArrayLength(Lines) - 1 do
    if CompareText(Copy(Trim(Lines[I]), 1, Length(Key) + 1), Key + '=') = 0 then
    begin
      Result := Trim(Copy(Trim(Lines[I]), Length(Key) + 2, MaxInt));
      Exit;
    end;
end;

function CompareVersions(const A, B: String): Integer;
var
  VA, VB: Int64;
begin
  if StrToVersion(A, VA) and StrToVersion(B, VB) then
    Result := ComparePackedVersion(VA, VB)
  else
    Result := CompareText(A, B);
end;

procedure DetectInstallState;
var
  State: String;
begin
  PreviousVersion := GetState('Version', '');
  State := GetState('State', '');
  DataDir := GetState('DataDir', '');
  PreviousPort := GetState('ApiPort', '');
  LegacyEnv := AddBackslash(LEGACY_DIR) + '.env';
  LegacyTask := RunHidden(SysExe('schtasks.exe'), '/Query /TN ' + Q(LEGACY_TASK), '') = 0;
  LegacyFound := (PreviousVersion = '') and FileExists(LegacyEnv);

  if PreviousVersion <> '' then
  begin
    if CompareVersions(PreviousVersion, '{#AppVersion}') > 0 then
    begin
      Mode := 'blocked';
      DetectSummary := 'ATLAS HCM ' + PreviousVersion + ' is installed, which is newer than this Setup ({#AppVersion}).';
    end
    else if RepairRequested or (State = 'Installing') or (State = 'Failed') or not ServiceExists(SERVICE_API) then
    begin
      Mode := 'repair';
      DetectSummary := 'ATLAS HCM ' + PreviousVersion + ' found (state: ' + State + '). Setup will repair it and keep all data.';
    end
    else if CompareVersions(PreviousVersion, '{#AppVersion}') = 0 then
    begin
      Mode := 'repair';
      DetectSummary := 'ATLAS HCM {#AppVersion} is already installed. Setup will re-check and repair it; data is kept.';
    end
    else
    begin
      Mode := 'upgrade';
      DetectSummary := 'ATLAS HCM ' + PreviousVersion + ' found. Setup will COPY_ONLY backup the database, '
        + 'replace application files under Program Files, and keep the data folder + .env '
        + '(including Evolution WhatsApp URL/port and JWT secrets). No uninstall-first.';
    end;
  end
  else if LegacyFound then
  begin
    Mode := 'adopt';
    PreviousPort := ReadEnvValue(LegacyEnv, 'AIRFARE_PORT');
    DetectSummary := 'An existing ATLAS deployment was found in ' + LEGACY_DIR;
    if LegacyTask then DetectSummary := DetectSummary + ' (scheduled task "' + LEGACY_TASK + '")';
    DetectSummary := DetectSummary + '. Setup will reuse its database and settings, copy its files to the data folder '
      + 'and replace the scheduled task with a Windows service. ' + LEGACY_DIR + ' is not deleted.';
  end
  else
  begin
    Mode := 'clean';
    DetectSummary := 'No previous installation found. This is a new installation.';
  end;

  if DataDir = '' then
  begin
    DataDir := DiscoverExistingDataDir;
    if DataDir <> '' then
      LogInfo('S01', 'Reusing existing data folder on this machine: ' + DataDir)
    else
      DataDir := DefaultDataDir;
  end;
  if PreviousPort = '' then PreviousPort := '{#DefaultApiPort}';
  LogInfo('S01', 'Detected mode ' + Mode + ': ' + DetectSummary + ' | DataDir=' + DataDir);
end;

function IsUpgradeLike: Boolean;
begin
  Result := (Mode = 'upgrade') or (Mode = 'repair');
end;

function HasExistingConfig: Boolean;
begin
  Result := IsUpgradeLike or (Mode = 'adopt');
end;
