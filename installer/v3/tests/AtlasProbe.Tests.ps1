# Pester 3.4+ tests for AtlasProbe. Read-only on the host: binds only throw-away local ports,
# never changes services, registry or databases. Run: Invoke-Pester .\tests\AtlasProbe.Tests.ps1

$Root = Split-Path -Parent $PSScriptRoot
$ProbeDir = Join-Path $Root "build\probe-test"
$Probe = Join-Path $ProbeDir "AtlasProbe.exe"
New-Item -ItemType Directory -Force $ProbeDir | Out-Null
$Csc = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $Csc /nologo /optimize+ /platform:x64 /target:exe /r:System.Management.dll /r:System.Data.dll "/out:$Probe" (Join-Path $Root "probe\AtlasProbe.cs") | Out-Null
if ($LASTEXITCODE -ne 0) { throw "AtlasProbe.cs does not compile" }

function Invoke-Probe {
    $out = & $Probe @args
    $code = $LASTEXITCODE
    $json = $out | ConvertFrom-Json
    return [pscustomobject]@{ Exit = $code; Json = $json }
}

function Get-FreePort {
    $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
    $l.Start(); $p = $l.LocalEndpoint.Port; $l.Stop()
    return $p
}

Describe "AtlasProbe general" {
    It "rejects an unknown command with E500" {
        $r = Invoke-Probe "nonsense"
        $r.Exit | Should Be 500
        $r.Json.code | Should Be "E500"
    }

    It "writes key=value facts with --out" {
        $file = Join-Path $TestDrive "out.txt"
        Invoke-Probe "port" "80000" "--out" $file | Out-Null
        (Get-Content $file)[0] | Should Be "code=E500"
    }

    It "reports pending reboot state as JSON" {
        $r = Invoke-Probe "pending-reboot"
        $r.Json.code | Should Not BeNullOrEmpty
    }
}

Describe "AtlasProbe port" {
    It "refuses ports outside 1024-65535" {
        (Invoke-Probe "port" "80").Exit | Should Be 500
        (Invoke-Probe "port" "abc").Exit | Should Be 500
    }

    It "accepts a free port" {
        $port = Get-FreePort
        $r = Invoke-Probe "port" "$port"
        $r.Exit | Should Be 0
        $r.Json.message | Should Match "available"
    }

    It "names the owner of a busy port (E501)" {
        $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Any, 0)
        $l.Start()
        try {
            $r = Invoke-Probe "port" "$($l.LocalEndpoint.Port)"
            $r.Exit | Should Be 501
            $r.Json.owner_pid | Should Be "$PID"
        } finally { $l.Stop() }
    }

    It "accepts a busy port owned by the allowed process tree" {
        $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Any, 0)
        $l.Start()
        try {
            $r = Invoke-Probe "port" "$($l.LocalEndpoint.Port)" "--allow-pid" "$PID"
            $r.Exit | Should Be 0
            $r.Json.owned_by_atlas | Should Be "1"
        } finally { $l.Stop() }
    }

    It "warns about well-known ports such as Remote Desktop" {
        $r = Invoke-Probe "port" "3389"
        $r.Json.warning | Should Match "Remote Desktop"
    }

    It "flags ports inside a Windows excluded range (E502) when one exists" {
        $starts = (netsh int ipv4 show excludedportrange protocol=tcp) |
            Where-Object { $_ -match '^\s*(\d+)\s+(\d+)' } |
            ForEach-Object { $null = $_ -match '^\s*(\d+)\s+(\d+)'; [int]$Matches[1] } |
            Where-Object { $_ -ge 1024 }
        if (-not $starts) { Set-TestInconclusive "No excluded port range above 1024 on this machine"; return }
        (Invoke-Probe "port" "$(@($starts)[0])").Exit | Should Be 502
    }

    It "suggests a free port that then tests green" {
        $r = Invoke-Probe "suggest-port" "20000"
        $r.Exit | Should Be 0
        (Invoke-Probe "port" $r.Json.port).Exit | Should Be 0
    }
}

Describe "AtlasProbe sql" {
    It "refuses system databases before connecting (E305)" {
        foreach ($db in @("master", "MSDB", "tempdb", "model")) {
            (Invoke-Probe "sql" "--server" "127.0.0.1" "--port" "1" "--database" $db).Exit | Should Be 305
        }
    }

    It "refuses database names that could break quoting (E500)" {
        (Invoke-Probe "sql" "--server" "127.0.0.1" "--database" "x];DROP").Exit | Should Be 500
    }

    It "reports an unreachable server as E301" {
        $port = Get-FreePort
        $r = Invoke-Probe "sql" "--server" "127.0.0.1" "--port" "$port" "--database" "HCM_Airfare_Management"
        $r.Exit | Should Be 301
    }

    It "requires a login name for SQL authentication (E302)" {
        $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
        $l.Start()
        try {
            $r = Invoke-Probe "sql" "--server" "127.0.0.1" "--port" "$($l.LocalEndpoint.Port)" "--auth" "sql" "--database" "X"
            $r.Exit | Should Be 302
        } finally { $l.Stop() }
    }

    It "deletes the password file after reading it" {
        $pw = Join-Path $TestDrive "pw.txt"
        Set-Content -Path $pw -Value "not-a-real-password"
        $port = Get-FreePort
        Invoke-Probe "sql" "--server" "127.0.0.1" "--port" "$port" "--auth" "sql" "--user" "u" "--password-file" $pw "--database" "X" | Out-Null
        Test-Path $pw | Should Be $false
    }
}

Describe "AtlasProbe verify-signature" {
    # Downloaded prerequisites carry embedded Authenticode signatures (catalog-signed OS files do not).
    $signed = @(
        (Join-Path $Root "build\cache\msodbcsql.msi"),
        (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"),
        (Join-Path $env:ProgramFiles "Microsoft\Edge\Application\msedge.exe")
    ) | Where-Object { (Test-Path $_) -and (Get-AuthenticodeSignature $_).Status -eq "Valid" } | Select-Object -First 1

    It "accepts a Microsoft-signed installer" {
        if (-not $signed) { Set-TestInconclusive "No embedded-signed Microsoft file available"; return }
        (Invoke-Probe "verify-signature" $signed "--subject" "Microsoft Corporation").Exit | Should Be 0
    }

    It "rejects the wrong publisher (E102)" {
        if (-not $signed) { Set-TestInconclusive "No embedded-signed Microsoft file available"; return }
        (Invoke-Probe "verify-signature" $signed "--subject" "Contoso Ltd").Exit | Should Be 102
    }

    It "rejects an unsigned file (E102)" {
        $f = Join-Path $TestDrive "unsigned.exe"
        [IO.File]::WriteAllBytes($f, [byte[]](0x4D, 0x5A, 0, 0))
        (Invoke-Probe "verify-signature" $f "--subject" "Microsoft Corporation").Exit | Should Be 102
    }
}

Describe "AtlasProbe cleanup-orphans" {
    It "deletes stale program files but refuses a DataDir-looking path" {
        $dir = Join-Path $TestDrive "install-clean"
        New-Item -ItemType Directory -Force (Join-Path $dir "runtime\x"), (Join-Path $dir "app\src") | Out-Null
        Set-Content (Join-Path $dir "runtime\x\keep.txt") "keep"
        Set-Content (Join-Path $dir "runtime\x\stale.txt") "stale"
        Set-Content (Join-Path $dir "app\src\keep.py") "keep"
        $keepHash = (Get-FileHash (Join-Path $dir "runtime\x\keep.txt") -Algorithm SHA256).Hash.ToLowerInvariant()
        $pyHash = (Get-FileHash (Join-Path $dir "app\src\keep.py") -Algorithm SHA256).Hash.ToLowerInvariant()
        $keepSize = (Get-Item (Join-Path $dir "runtime\x\keep.txt")).Length
        $pySize = (Get-Item (Join-Path $dir "app\src\keep.py")).Length
        Set-Content (Join-Path $dir "install-manifest.json") @"
{"version":"3.0.15","files":[
{"path":"runtime/x/keep.txt","size":$keepSize,"sha256":"$keepHash"},
{"path":"app/src/keep.py","size":$pySize,"sha256":"$pyHash"}
]}
"@
        $r = Invoke-Probe "cleanup-orphans" $dir
        $r.Exit | Should Be 0
        $r.Json.deleted_count | Should Be "1"
        Test-Path (Join-Path $dir "runtime\x\stale.txt") | Should Be $false
        Test-Path (Join-Path $dir "runtime\x\keep.txt") | Should Be $true

        $data = Join-Path $TestDrive "data-clean"
        New-Item -ItemType Directory -Force (Join-Path $data "config"), (Join-Path $data "attachments") | Out-Null
        Set-Content (Join-Path $data "config\.env") "AIRFARE_PORT=3389"
        $r2 = Invoke-Probe "cleanup-orphans" $data
        $r2.Exit | Should Be 201
    }
}

Describe "AtlasProbe verify-manifest" {
    $dir = Join-Path $TestDrive "install"
    New-Item -ItemType Directory -Force (Join-Path $dir "app") | Out-Null
    $file = Join-Path $dir "app\a.txt"
    [IO.File]::WriteAllText($file, "hello")
    $hash = (Get-FileHash $file -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText((Join-Path $dir "install-manifest.json"), "{`"files`":[{`"path`":`"app/a.txt`",`"size`":5,`"sha256`":`"$hash`"}]}")

    It "passes when every file matches" {
        (Invoke-Probe "verify-manifest" $dir).Exit | Should Be 0
    }

    It "detects a changed file (E203)" {
        [IO.File]::WriteAllText($file, "HELLO")
        (Invoke-Probe "verify-manifest" $dir).Exit | Should Be 203
    }

    It "detects a missing manifest (E203)" {
        (Invoke-Probe "verify-manifest" $TestDrive).Exit | Should Be 203
    }
}
