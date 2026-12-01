// Wizard pages. Database and port pages cannot be left until AtlasProbe reports green.

var
  SystemPage: TOutputMsgMemoWizardPage;
  DataDirPage: TInputDirWizardPage;
  DbPage: TWizardPage;
  PortPage: TWizardPage;
  AdminPage: TInputQueryWizardPage;
  OptionsPage: TInputQueryWizardPage;
  { Port shown when PrefillFromSettings ran — BuildAnswers sets port_changed only if operator edits it. }
  PrefillWaPort: Integer;

  DbServer, DbInstance, DbPort, DbName, DbUser: TNewEdit;
  DbPassword: TPasswordEdit;
  DbAuth: TNewComboBox;
  DbEncrypt, DbTrust, DbInstallLocal: TNewCheckBox;
  DbStatus: TNewStaticText;
  DbState: String;
  DbVerified: Boolean;

  ApiPort: TNewEdit;
  ApiBind: TNewComboBox;
  ApiFirewall: TNewCheckBox;
  PortStatus: TNewStaticText;
  PortVerified: Boolean;
  PortOwnedByAtlas: Boolean;
  PortOwnerPid: String;

  SystemBlocker: String;

function IsWindowsAuth: Boolean;
begin
  Result := DbAuth.ItemIndex = 0;
end;

function AddLabel(Page: TWizardPage; const Caption: String; Top: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.Caption := Caption;
  Result.Top := ScaleY(Top);
  Result.Left := 0;
end;

function AddEdit(Page: TWizardPage; const Value: String; Top, Left, Width: Integer): TNewEdit;
begin
  Result := TNewEdit.Create(Page);
  Result.Parent := Page.Surface;
  Result.Text := Value;
  Result.Top := ScaleY(Top);
  Result.Left := ScaleX(Left);
  Result.Width := ScaleX(Width);
end;

function AddStatus(Page: TWizardPage; Top: Integer): TNewStaticText;
begin
  Result := TNewStaticText.Create(Page);
  Result.Parent := Page.Surface;
  Result.AutoSize := False;
  Result.WordWrap := True;
  Result.Top := ScaleY(Top);
  Result.Width := Page.SurfaceWidth;
  Result.Height := ScaleY(48);
  Result.Caption := 'Not tested yet.';
end;

procedure SetStatus(Lbl: TNewStaticText; Ok: Boolean; const Text: String);
begin
  Lbl.Caption := Text;
  if Ok then Lbl.Font.Color := $006400 else Lbl.Font.Color := $0000C0;
end;

// ------------------------------------------------------------------ system check

function SystemReport: String;
var
  Ver: TWindowsVersion;
  Free, Total: Int64;
  KV: TStringList;
  Drive: String;
begin
  SystemBlocker := '';
  GetWindowsVersionEx(Ver);
  Result := 'Windows ' + IntToStr(Ver.Major) + '.' + IntToStr(Ver.Minor) + ' build ' + IntToStr(Ver.Build);
  if Ver.ProductType <> VER_NT_WORKSTATION then Result := Result + ' (Server)';
  Result := Result + #13#10;
  if not DotNetOk then
    SystemBlocker := '.NET Framework 4.7.2 or later is required (it ships with Windows Server 2019 and Windows 10 1809).';
  Drive := ExtractFileDrive(DataDir);
  if GetSpaceOnDisk64(Drive + '\', Free, Total) then
  begin
    Result := Result + 'Free space on ' + Drive + ': ' + IntToStr(Free div 1073741824) + ' GB' + #13#10;
    if Free < Int64(2147483648) then
      SystemBlocker := 'At least 2 GB free space is needed on ' + Drive + ' for the data folder.';
  end;
  KV := TStringList.Create;
  try
    if RunProbe('pending-reboot', KV) <> 0 then
      Result := Result + 'Note: Windows has a restart pending (' + KVGet(KV, 'message') + '). Setup can continue.' + #13#10;
  finally
    KV.Free;
  end;
  Result := Result + #13#10 + DetectSummary + #13#10 + #13#10 + 'Prerequisites:' + #13#10 + DepSummary;
  if SystemBlocker <> '' then Result := Result + #13#10 + 'BLOCKED: ' + SystemBlocker;
end;

// ------------------------------------------------------------------ database page

function DbProbeArgs(const PwFile: String): String;
begin
  Result := 'sql --server ' + Q(Trim(DbServer.Text)) + ' --database ' + Q(Trim(DbName.Text));
  if Trim(DbPort.Text) <> '' then Result := Result + ' --port ' + Trim(DbPort.Text);
  if Trim(DbInstance.Text) <> '' then Result := Result + ' --instance ' + Q(Trim(DbInstance.Text));
  if IsWindowsAuth then Result := Result + ' --auth windows'
  else Result := Result + ' --auth sql --user ' + Q(Trim(DbUser.Text)) + ' --password-file ' + Q(PwFile);
  if DbEncrypt.Checked then Result := Result + ' --encrypt 1' else Result := Result + ' --encrypt 0';
  if DbTrust.Checked then Result := Result + ' --trust 1' else Result := Result + ' --trust 0';
end;

function TestDatabase: Boolean;
var
  KV: TStringList;
  PwFile: String;
  Lines: TArrayOfString;
  Code: Integer;
begin
  PwFile := ExpandConstant('{tmp}\sql-pw.txt');
  if not IsWindowsAuth then
  begin
    SetArrayLength(Lines, 1);
    Lines[0] := DbPassword.Text;
    SaveStringsToUTF8File(PwFile, Lines, False);
  end;
  KV := TStringList.Create;
  try
    DbStatus.Caption := 'Testing...';
    Code := RunProbe(DbProbeArgs(PwFile), KV);
    DeleteFile(PwFile);
    Result := Code = 0;
    DbState := KVGet(KV, 'db_state');
    SetStatus(DbStatus, Result, ProbeMessage(KV));
    if Result then LogInfo('S01', 'Database check OK: ' + KVGet(KV, 'message'))
    else LogWarn('S01', KVGet(KV, 'code'), 'Database check: ' + KVGet(KV, 'message'));
  finally
    KV.Free;
  end;
  DbVerified := Result;
end;

procedure DbTestClick(Sender: TObject);
begin
  TestDatabase;
end;

procedure DbAuthChange(Sender: TObject);
begin
  DbUser.Enabled := not IsWindowsAuth;
  DbPassword.Enabled := not IsWindowsAuth;
  DbVerified := False;
end;

procedure DbFieldChange(Sender: TObject);
begin
  DbVerified := False;
end;

procedure DbInstallLocalChange(Sender: TObject);
begin
  SqlInstallChosen := DbInstallLocal.Visible and DbInstallLocal.Checked;
  DbVerified := False;
  if SqlInstallChosen then
  begin
    DbServer.Text := '127.0.0.1';
    DbInstance.Text := '';
    DbPort.Text := '1433';
    DbAuth.ItemIndex := 0;
    DbState := 'new server; the database will be created';
    DbStatus.Font.Color := clWindowText;
    DbStatus.Caption := 'No SQL Server was found on this computer. Setup will install SQL Server 2025 Express ' +
      '(default instance, port 1433, Windows authentication) and create the database.';
  end
  else
    DbStatus.Caption := 'Not tested yet.';
  DbServer.Enabled := not SqlInstallChosen;
  DbInstance.Enabled := not SqlInstallChosen;
  DbPort.Enabled := not SqlInstallChosen;
  DbAuth.Enabled := not SqlInstallChosen;
  DbAuthChange(nil);
end;

procedure CreateDbPage(After: Integer);
var
  Btn: TNewButton;
  Lbl: TNewStaticText;
  SqlInstallParam: String;
begin
  DbPage := CreateCustomPage(After, 'Database', 'Microsoft SQL Server that holds the ATLAS HCM database.');
  AddLabel(DbPage, 'Server (host name or IP):', 0);
  DbServer := AddEdit(DbPage, ExpandConstant('{param:SQLSERVER|127.0.0.1}'), 16, 0, 200);
  Lbl := AddLabel(DbPage, 'Instance (optional):', 0);
  Lbl.Left := ScaleX(210);
  DbInstance := AddEdit(DbPage, ExpandConstant('{param:SQLINSTANCE|}'), 16, 210, 110);
  Lbl := AddLabel(DbPage, 'MSSQL port:', 0);
  Lbl.Left := ScaleX(330);
  DbPort := AddEdit(DbPage, ExpandConstant('{param:SQLPORT|1433}'), 16, 330, 70);
  DbPort.Font.Style := [fsBold];

  AddLabel(DbPage, 'Authentication:', 46);
  DbAuth := TNewComboBox.Create(DbPage);
  DbAuth.Parent := DbPage.Surface;
  DbAuth.Style := csDropDownList;
  DbAuth.Items.Add('Windows authentication (service account, recommended)');
  DbAuth.Items.Add('SQL Server login');
  if Lowercase(ExpandConstant('{param:SQLAUTH|windows}')) = 'sql' then DbAuth.ItemIndex := 1 else DbAuth.ItemIndex := 0;
  DbAuth.Top := ScaleY(62);
  DbAuth.Width := ScaleX(320);
  DbAuth.OnChange := @DbAuthChange;

  AddLabel(DbPage, 'SQL login:', 92);
  DbUser := AddEdit(DbPage, ExpandConstant('{param:SQLUSER|}'), 108, 0, 155);
  Lbl := AddLabel(DbPage, 'Password:', 92);
  Lbl.Left := ScaleX(165);
  DbPassword := TPasswordEdit.Create(DbPage);
  DbPassword.Parent := DbPage.Surface;
  DbPassword.Top := ScaleY(108);
  DbPassword.Left := ScaleX(165);
  DbPassword.Width := ScaleX(155);

  AddLabel(DbPage, 'Database name:', 138);
  DbName := AddEdit(DbPage, ExpandConstant('{param:DBNAME|HCM_Airfare_Management}'), 154, 0, 320);

  DbEncrypt := TNewCheckBox.Create(DbPage);
  DbEncrypt.Parent := DbPage.Surface;
  DbEncrypt.Caption := 'Encrypt connection';
  DbEncrypt.Checked := True;
  DbEncrypt.Top := ScaleY(184);
  DbEncrypt.Width := ScaleX(150);
  DbTrust := TNewCheckBox.Create(DbPage);
  DbTrust.Parent := DbPage.Surface;
  DbTrust.Caption := 'Trust server certificate (self-signed)';
  DbTrust.Checked := True;
  DbTrust.Top := ScaleY(184);
  DbTrust.Left := ScaleX(160);
  DbTrust.Width := ScaleX(240);

  Btn := TNewButton.Create(DbPage);
  Btn.Parent := DbPage.Surface;
  Btn.Caption := 'Test connection';
  Btn.Top := ScaleY(206);
  Btn.Width := ScaleX(120);
  Btn.Height := ScaleY(24);
  Btn.OnClick := @DbTestClick;
  DbStatus := AddStatus(DbPage, 236);

  DbInstallLocal := TNewCheckBox.Create(DbPage);
  DbInstallLocal.Parent := DbPage.Surface;
  DbInstallLocal.Caption := 'Install SQL Server 2025 Express on this computer';
  DbInstallLocal.Top := ScaleY(210);
  DbInstallLocal.Left := ScaleX(130);
  DbInstallLocal.Width := DbPage.SurfaceWidth - ScaleX(130);
  // Offered only when this computer has no SQL Server and none is being kept from a previous install.
  DbInstallLocal.Visible := (LocalSqlInstances = '') and not HasExistingConfig;
  SqlInstallParam := Lowercase(ExpandConstant('{param:SQLINSTALL|auto}'));
  if SqlInstallParam = 'auto' then
    DbInstallLocal.Checked := (Lowercase(Trim(DbServer.Text)) = '127.0.0.1') or (Lowercase(Trim(DbServer.Text)) = 'localhost')
  else
    DbInstallLocal.Checked := SqlInstallParam = '1';
  DbInstallLocal.OnClick := @DbInstallLocalChange;

  DbServer.OnChange := @DbFieldChange;
  DbInstance.OnChange := @DbFieldChange;
  DbPort.OnChange := @DbFieldChange;
  DbName.OnChange := @DbFieldChange;
  DbUser.OnChange := @DbFieldChange;
  DbPassword.OnChange := @DbFieldChange;
  DbAuthChange(nil);
  DbInstallLocalChange(nil);
end;

// ------------------------------------------------------------------ application port page

function BindAddress: String;
begin
  if ApiBind.ItemIndex = 1 then Result := '127.0.0.1' else Result := '0.0.0.0';
end;

procedure PortSuggestClick(Sender: TObject); forward;

function TestPort: Boolean;
var
  KV: TStringList;
  Code: Integer;
  Report, Path: String;
  Choice: Integer;
begin
  KV := TStringList.Create;
  try
    Code := RunProbe('port ' + Trim(ApiPort.Text) + ' --bind ' + BindAddress, KV);
    PortOwnedByAtlas := KVGet(KV, 'owned_by_atlas') = '1';
    PortOwnerPid := KVGet(KV, 'owner_pid');
    Path := KVGet(KV, 'owner_path');
    Report := 'PORT STATUS REPORT' + #13#10
      + '  Port:     ' + Trim(ApiPort.Text) + ' / TCP / bind ' + BindAddress + #13#10
      + '  Methods:  ' + KVGet(KV, 'methods') + #13#10
      + '  Result:   ' + KVGet(KV, 'code') + ' — ' + KVGet(KV, 'message') + #13#10
      + '  Owner:    PID ' + PortOwnerPid + ' / ' + KVGet(KV, 'owner_name');
    if Path <> '' then Report := Report + #13#10 + '  Path:     ' + Path;
    if KVGet(KV, 'hint') <> '' then Report := Report + #13#10 + '  Hint:     ' + KVGet(KV, 'hint');
    LogInfo('S01', Report);

    if (Code <> 0) and (KVGet(KV, 'foreign') = '1') and not WizardSilent then
    begin
      Choice := SuppressibleMsgBox(
        Report + #13#10#13#10
        + 'This is NOT an ATLAS process. Setup will never kill it for you.' + #13#10#13#10
        + 'Yes = suggest a free port' + #13#10
        + 'No  = abort and free the port yourself' + #13#10
        + 'Cancel = stay on this page',
        mbConfirmation, MB_YESNOCANCEL, IDCANCEL);
      if Choice = IDYES then
      begin
        PortSuggestClick(nil);
        Result := PortVerified;
        Exit;
      end;
      if Choice = IDNO then
      begin
        Result := False;
        SetStatus(PortStatus, False, 'Aborted: free port ' + Trim(ApiPort.Text) + ' or choose another.');
        PortVerified := False;
        Exit;
      end;
    end;

    Result := Code = 0;
    SetStatus(PortStatus, Result, ProbeMessage(KV));
    if Result then LogInfo('S01', 'Port check OK: ' + KVGet(KV, 'message'))
    else LogWarn('S01', KVGet(KV, 'code'), 'Port check: ' + KVGet(KV, 'message'));
  finally
    KV.Free;
  end;
  PortVerified := Result;
end;

procedure PortTestClick(Sender: TObject);
begin
  TestPort;
end;

procedure PortSuggestClick(Sender: TObject);
var
  KV: TStringList;
begin
  KV := TStringList.Create;
  try
    if RunProbe('suggest-port 8443', KV) = 0 then
    begin
      ApiPort.Text := KVGet(KV, 'port');
      TestPort;
    end
    else
      SetStatus(PortStatus, False, KVGet(KV, 'message'));
  finally
    KV.Free;
  end;
end;

procedure PortFieldChange(Sender: TObject);
begin
  PortVerified := False;
end;

procedure CreatePortPage(After: Integer);
var
  Btn: TNewButton;
begin
  PortPage := CreateCustomPage(After, 'Application port', 'The port users open in the browser to reach ATLAS HCM.');
  AddLabel(PortPage, 'Application port:', 0);
  ApiPort := AddEdit(PortPage, ExpandConstant('{param:APIPORT|}'), 18, 0, 110);
  if ApiPort.Text = '' then ApiPort.Text := PreviousPort;
  ApiPort.Font.Size := 14;
  ApiPort.Font.Style := [fsBold];
  ApiPort.Height := ScaleY(30);
  ApiPort.OnChange := @PortFieldChange;

  Btn := TNewButton.Create(PortPage);
  Btn.Parent := PortPage.Surface;
  Btn.Caption := 'Test port';
  Btn.Top := ScaleY(20);
  Btn.Left := ScaleX(120);
  Btn.Width := ScaleX(90);
  Btn.Height := ScaleY(26);
  Btn.OnClick := @PortTestClick;
  Btn := TNewButton.Create(PortPage);
  Btn.Parent := PortPage.Surface;
  Btn.Caption := 'Suggest a free port';
  Btn.Top := ScaleY(20);
  Btn.Left := ScaleX(216);
  Btn.Width := ScaleX(130);
  Btn.Height := ScaleY(26);
  Btn.OnClick := @PortSuggestClick;

  AddLabel(PortPage, 'Listen on:', 60);
  ApiBind := TNewComboBox.Create(PortPage);
  ApiBind.Parent := PortPage.Surface;
  ApiBind.Style := csDropDownList;
  ApiBind.Items.Add('All network cards (0.0.0.0) - users on the LAN can connect');
  ApiBind.Items.Add('This computer only (127.0.0.1)');
  if GetState('BindAddress', ExpandConstant('{param:BIND|0.0.0.0}')) = '127.0.0.1' then ApiBind.ItemIndex := 1
  else ApiBind.ItemIndex := 0;
  ApiBind.Top := ScaleY(76);
  ApiBind.Width := ScaleX(340);
  ApiBind.OnChange := @PortFieldChange;

  ApiFirewall := TNewCheckBox.Create(PortPage);
  ApiFirewall.Parent := PortPage.Surface;
  ApiFirewall.Caption := 'Open Windows Firewall for this port (Domain and Private networks only)';
  ApiFirewall.Checked := ExpandConstant('{param:FIREWALL|1}') = '1';
  ApiFirewall.Top := ScaleY(106);
  ApiFirewall.Width := PortPage.SurfaceWidth;
  PortStatus := AddStatus(PortPage, 134);
end;

// ------------------------------------------------------------------ admin + options

procedure CreateAdminPage(After: Integer);
begin
  AdminPage := CreateInputQueryPage(After, 'Administrator', 'First ATLAS HCM administrator account.',
    'This account signs in to ATLAS HCM. Use at least 12 characters with letters and digits.');
  AdminPage.Add('User name:', False);
  AdminPage.Add('Password:', True);
  AdminPage.Add('Confirm password:', True);
  AdminPage.Values[0] := ExpandConstant('{param:ADMINUSER|admin}');
end;

procedure CreateOptionsPage(After: Integer);
begin
  OptionsPage := CreateInputQueryPage(After, 'WhatsApp and local AI', 'Settings for the optional components.',
    'Default WhatsApp mode is native (/WAMODE=native): host Node.js + PostgreSQL running Evolution API (evolution-foundation/evolution-api). Docker Desktop is optional (/WAMODE=docker). Leave ports alone unless another program uses them.');
  OptionsPage.Add('WhatsApp gateway port:', False);
  OptionsPage.Add('PostgreSQL port (native WhatsApp DB):', False);
  OptionsPage.Add('PostgreSQL superuser password (native WhatsApp DB):', True);
  OptionsPage.Add('AI chat model:', False);
  OptionsPage.Add('AI embedding model:', False);
  OptionsPage.Values[0] := ExpandConstant('{param:WAPORT|8080}');
  OptionsPage.Values[1] := ExpandConstant('{param:PGPORT|5432}');
  OptionsPage.Values[3] := ExpandConstant('{param:AICHAT|qwen2.5:3b-instruct}');
  OptionsPage.Values[4] := ExpandConstant('{param:AIEMBED|nomic-embed-text}');
  PrefillWaPort := StrToIntDef(OptionsPage.Values[0], 8080);
end;

function PortFromUrl(const Url: String): Integer;
var
  P, Colon, Slash: Integer;
  Tail, Digits: String;
  I: Integer;
begin
  { Parse http://host:PORT/... → PORT. Returns 0 when missing. }
  Result := 0;
  P := Pos('://', Url);
  if P > 0 then Tail := Copy(Url, P + 3, MaxInt) else Tail := Url;
  Colon := Pos(':', Tail);
  if Colon <= 0 then Exit;
  Digits := Copy(Tail, Colon + 1, MaxInt);
  Slash := Pos('/', Digits);
  if Slash > 0 then Digits := Copy(Digits, 1, Slash - 1);
  for I := 1 to Length(Digits) do
    if (Digits[I] < '0') or (Digits[I] > '9') then Exit;
  Result := StrToIntDef(Digits, 0);
end;

// Upgrade, repair and adopt keep WhatsApp port + AI models already configured.
procedure PrefillFromSettings(const Path: String);
var
  V: String;
  WaPort: Integer;
  EvoEnv: String;
begin
  V := ReadEnvValue(Path, 'AIRFARE_EVOLUTION_BASE_URL');
  WaPort := PortFromUrl(V);
  { If ATLAS .env still says 8080 but Evolution listens elsewhere, prefer Evolution SERVER_PORT. }
  if (WaPort <= 0) or (WaPort = 8080) then
  begin
    EvoEnv := AddBackslash(WizardDirValue) + 'evolution-api\.env';
    if FileExists(EvoEnv) then
    begin
      V := ReadEnvValue(EvoEnv, 'SERVER_PORT');
      if StrToIntDef(V, 0) > 0 then WaPort := StrToIntDef(V, WaPort);
    end;
  end;
  if WaPort > 0 then
  begin
    OptionsPage.Values[0] := IntToStr(WaPort);
    PrefillWaPort := WaPort;
  end;
  V := ReadEnvValue(Path, 'AIRFARE_AI_OLLAMA_MODEL');
  if V <> '' then OptionsPage.Values[3] := V;
  V := ReadEnvValue(Path, 'AIRFARE_AI_EMBED_MODEL');
  if V <> '' then OptionsPage.Values[4] := V;
end;

function StrongPassword(const P: String): Boolean;
var
  I: Integer;
  HasLetter, HasDigit: Boolean;
begin
  HasLetter := False;
  HasDigit := False;
  for I := 1 to Length(P) do
  begin
    if ((P[I] >= 'a') and (P[I] <= 'z')) or ((P[I] >= 'A') and (P[I] <= 'Z')) then HasLetter := True;
    if (P[I] >= '0') and (P[I] <= '9') then HasDigit := True;
  end;
  Result := (Length(P) >= 12) and HasLetter and HasDigit;
end;

function WhatsAppConfigured: Boolean;
begin
  Result := WhatsAppRunning
    or FileExists(AddBackslash(WizardDirValue) + 'evolution-api\.env')
    or FileExists(AddBackslash(WizardDirValue) + 'docker\evolution\.env');
end;

function NeedsPgPassword: Boolean;
begin
  { Docker Compose brings its own Postgres — no host postgres superpassword. }
  Result := WhatsAppModeNative and not WhatsAppConfigured;
end;
