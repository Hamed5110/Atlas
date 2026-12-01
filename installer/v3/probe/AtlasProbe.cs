// AtlasProbe: wizard-time checks the Pascal script cannot do cleanly.
// Built with the in-box .NET Framework 4.8 csc.exe (C# 5): no interpolation, no ?. operator.
//
//   AtlasProbe port <n> [--bind 0.0.0.0] [--allow-pid <pid>] [--out file]
//   AtlasProbe suggest-port <start> [--out file]
//   AtlasProbe sql --server <host> [--port <n>] [--instance <name>] --auth windows|sql
//                  [--user <u>] [--password-file <f>] --database <db> [--encrypt 0|1] [--trust 0|1] [--out file]
//   AtlasProbe sql-instances [--out file]
//   AtlasProbe verify-signature <file> [--subject "Microsoft Corporation"] [--out file]
//   AtlasProbe verify-manifest <installDir> [--out file]
//   AtlasProbe cleanup-orphans <installDir> [--keep evolution-api] [--keep docker] [--dry-run] [--out file]
//   AtlasProbe pending-reboot [--out file]
//
// Every command prints one JSON object on stdout and, with --out, writes the same facts as
// key=value lines (the Pascal side reads those). Exit code 0 = OK, otherwise the numeric part
// of the error code (E501 -> 501) so the installer can gate on it without parsing.

using System;
using System.Collections.Generic;
using System.Data.SqlClient;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32;

[assembly: System.Reflection.AssemblyTitle("ATLAS HCM Setup Probe")]
[assembly: System.Reflection.AssemblyProduct("ATLAS HCM")]
[assembly: System.Reflection.AssemblyVersion("3.0.0.0")]

namespace Atlas.Setup
{
    internal sealed class Result
    {
        private readonly List<KeyValuePair<string, string>> _items = new List<KeyValuePair<string, string>>();
        public string Code = "OK";

        public Result Set(string key, object value)
        {
            string text = value == null ? "" : Convert.ToString(value, CultureInfo.InvariantCulture);
            _items.RemoveAll(delegate(KeyValuePair<string, string> kv) { return kv.Key == key; });
            _items.Add(new KeyValuePair<string, string>(key, text));
            return this;
        }

        public Result Fail(string code, string message)
        {
            Code = code;
            Set("message", message);
            return this;
        }

        public int ExitCode
        {
            get
            {
                if (Code == "OK") return 0;
                int n;
                return int.TryParse(Code.TrimStart('E', 'W'), out n) ? n : 599;
            }
        }

        public string ToJson()
        {
            var sb = new StringBuilder("{\"code\":\"").Append(Escape(Code)).Append('"');
            foreach (var kv in _items)
                sb.Append(",\"").Append(Escape(kv.Key)).Append("\":\"").Append(Escape(kv.Value)).Append('"');
            return sb.Append('}').ToString();
        }

        public string ToKeyValues()
        {
            var sb = new StringBuilder("code=").Append(Code).Append("\r\n");
            foreach (var kv in _items)
                sb.Append(kv.Key).Append('=').Append(kv.Value.Replace("\r", " ").Replace("\n", " ")).Append("\r\n");
            return sb.ToString();
        }

        private static string Escape(string s)
        {
            var sb = new StringBuilder();
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4"));
                        else sb.Append(c);
                        break;
                }
            }
            return sb.ToString();
        }
    }

    internal static class Program
    {
        private static readonly Dictionary<int, string> WellKnown = new Dictionary<int, string>
        {
            { 80, "HTTP / IIS" }, { 443, "HTTPS / IIS" }, { 1433, "SQL Server" },
            { 3389, "Windows Remote Desktop (default)" }, { 5432, "PostgreSQL" },
            { 8080, "WhatsApp gateway (Evolution API)" }, { 11434, "Ollama (local AI)" },
        };

        private static readonly HashSet<string> SystemDatabases = new HashSet<string>(
            new[] { "master", "model", "msdb", "tempdb", "distribution", "ReportServer", "ReportServerTempDB", "SSISDB" },
            StringComparer.OrdinalIgnoreCase);

        private static int Main(string[] args)
        {
            Result result;
            Dictionary<string, string> opts;
            List<string> positional;
            Parse(args, out opts, out positional);
            try
            {
                string command = positional.Count > 0 ? positional[0].ToLowerInvariant() : "";
                switch (command)
                {
                    case "port": result = PortCommand(positional, opts); break;
                    case "suggest-port": result = SuggestPort(positional, opts); break;
                    case "sql": result = SqlCommand(opts); break;
                    case "sql-instances": result = SqlInstances(); break;
                    case "verify-signature": result = VerifySignature(positional, opts); break;
                    case "verify-manifest": result = VerifyManifest(positional); break;
                    case "cleanup-orphans": result = CleanupOrphans(positional, opts); break;
                    case "pending-reboot": result = PendingReboot(); break;
                    default:
                        result = new Result().Fail("E500", "Unknown command. See the header of AtlasProbe.cs for usage.");
                        break;
                }
            }
            catch (Exception ex)
            {
                result = new Result().Fail("E599", ex.Message).Set("stack", ex.ToString());
            }
            string outPath;
            if (opts.TryGetValue("out", out outPath) && outPath.Length > 0)
                File.WriteAllText(outPath, result.ToKeyValues(), new UTF8Encoding(false));
            Console.Out.WriteLine(result.ToJson());
            return result.ExitCode;
        }

        private static void Parse(string[] args, out Dictionary<string, string> opts, out List<string> positional)
        {
            opts = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            positional = new List<string>();
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i].StartsWith("--"))
                {
                    string key = args[i].Substring(2);
                    string value = (i + 1 < args.Length && !args[i + 1].StartsWith("--")) ? args[++i] : "1";
                    opts[key] = value;
                }
                else positional.Add(args[i]);
            }
        }

        private static string Opt(Dictionary<string, string> opts, string key, string fallback)
        {
            string value;
            return opts.TryGetValue(key, out value) ? value : fallback;
        }

        // ---------------------------------------------------------------- ports

        private static Result PortCommand(List<string> positional, Dictionary<string, string> opts)
        {
            var r = new Result();
            int port;
            if (positional.Count < 2 || !int.TryParse(positional[1], out port) || port < 1024 || port > 65535)
                return r.Fail("E500", "Enter a port between 1024 and 65535.");
            r.Set("port", port);
            string bind = Opt(opts, "bind", "0.0.0.0");
            int allowPid;
            int.TryParse(Opt(opts, "allow-pid", "0"), out allowPid);
            string warning;
            if (WellKnown.TryGetValue(port, out warning)) r.Set("warning", "Port " + port + " is commonly used by " + warning + ".");

            var reserved = FindExcludedRange(port);
            if (reserved != null)
                return r.Set("reserved", reserved).Fail("E502", "Port " + port + " is inside a range Windows reserves (" + reserved + "), often for Hyper-V, WSL or Docker. Choose another port.");

            // Multi-method: GetExtendedTcpTable (LISTEN + PID) then exclusive TcpListener bind
            // (IPv4 + IPv6). netstat/Get-NetTCPConnection are equivalents; we use the native table
            // so we do not depend on PowerShell. TIME_WAIT rows are not LISTEN and usually do not
            // block a new listener; if bind still fails with no owner, surface a hint.
            r.Set("protocol", "tcp").Set("methods", "GetExtendedTcpTable+TcpListener.bind");
            int ownerPid = ListeningPid(port);
            if (ownerPid > 0)
            {
                string name = ProcessName(ownerPid);
                string path = ProcessPath(ownerPid);
                r.Set("owner_pid", ownerPid).Set("owner_name", name).Set("owner_path", path);
                if (allowPid > 0 && IsSameOrChild(ownerPid, allowPid))
                    return r.Set("owned_by_atlas", 1).Set("foreign", 0)
                        .Set("message", "Port " + port + " is used by the existing ATLAS service; it will be reused.");
                if (IsAtlasProcess(ownerPid))
                    return r.Set("owned_by_atlas", 1).Set("foreign", 0)
                        .Set("message", "Port " + port + " is used by our ATLAS process (" + name + ", PID " + ownerPid
                            + (path.Length > 0 ? ", " + path : "") + "); Setup will stop it before replacing files.");
                return r.Set("owned_by_atlas", 0).Set("foreign", 1)
                    .Fail("E501", "Port " + port + " is in use by FOREIGN process " + name + " (PID " + ownerPid
                        + (path.Length > 0 ? ", " + path : "") + "). Choose another port, or stop that program yourself.");
            }

            string bindError = TryBind(bind, port);
            if (bindError != null)
            {
                r.Set("bind_error", bindError).Set("hint",
                    "No LISTEN owner found (TIME_WAIT alone rarely blocks listen). Check excluded ranges, IPv6, or a process without a resolvable PID.");
                return r.Fail("E501", "Port " + port + " cannot be opened: " + bindError);
            }
            return r.Set("message", "Port " + port + " is available (LISTEN table empty; bind OK on " + bind + ").");
        }

        private static Result SuggestPort(List<string> positional, Dictionary<string, string> opts)
        {
            int start;
            if (positional.Count < 2 || !int.TryParse(positional[1], out start)) start = 8443;
            for (int p = Math.Max(1024, start); p <= 65535; p++)
            {
                if (WellKnown.ContainsKey(p)) continue;
                if (FindExcludedRange(p) != null || ListeningPid(p) > 0) continue;
                if (TryBind("0.0.0.0", p) == null)
                    return new Result().Set("port", p).Set("message", "Port " + p + " is free.");
            }
            return new Result().Fail("E501", "No free port found from " + start + ".");
        }

        private static string TryBind(string bind, int port)
        {
            IPAddress address;
            if (!IPAddress.TryParse(bind, out address)) address = IPAddress.Any;
            var targets = new List<IPAddress> { address };
            if (address.Equals(IPAddress.Any) && Socket.OSSupportsIPv6) targets.Add(IPAddress.IPv6Any);
            foreach (var target in targets)
            {
                TcpListener listener = null;
                try
                {
                    listener = new TcpListener(target, port);
                    listener.ExclusiveAddressUse = true;
                    listener.Start();
                }
                catch (SocketException ex)
                {
                    return ex.Message + " (" + target + ")";
                }
                finally
                {
                    if (listener != null) listener.Stop();
                }
            }
            return null;
        }

        private static string FindExcludedRange(int port)
        {
            foreach (string proto in new[] { "ipv4", "ipv6" })
            {
                string output = Run("netsh.exe", "int " + proto + " show excludedportrange protocol=tcp");
                foreach (Match m in Regex.Matches(output, @"^\s*(\d+)\s+(\d+)", RegexOptions.Multiline))
                {
                    int lo = int.Parse(m.Groups[1].Value), hi = int.Parse(m.Groups[2].Value);
                    if (port >= lo && port <= hi) return lo + "-" + hi;
                }
            }
            return null;
        }

        private static string Run(string exe, string arguments)
        {
            try
            {
                var psi = new ProcessStartInfo(exe, arguments)
                {
                    UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true, CreateNoWindow = true,
                };
                using (var p = Process.Start(psi))
                {
                    string text = p.StandardOutput.ReadToEnd();
                    p.WaitForExit(10000);
                    return text;
                }
            }
            catch (Exception)
            {
                return "";
            }
        }

        [DllImport("iphlpapi.dll", SetLastError = true)]
        private static extern uint GetExtendedTcpTable(IntPtr table, ref int size, bool order, int af, int tableClass, uint reserved);

        private const int TcpTableOwnerPidListener = 3;

        private static int ListeningPid(int port)
        {
            int pid = ListeningPid(port, 2, 24, 8, 20);    // AF_INET: row = state,local addr,local port,remote addr,remote port,pid
            if (pid > 0) return pid;
            return ListeningPid(port, 23, 56, 20, 52);     // AF_INET6: addr[16],scope,port,raddr[16],rscope,rport,state,pid
        }

        private static int ListeningPid(int port, int af, int rowSize, int portOffset, int pidOffset)
        {
            int size = 0;
            GetExtendedTcpTable(IntPtr.Zero, ref size, false, af, TcpTableOwnerPidListener, 0);
            IntPtr buffer = Marshal.AllocHGlobal(size);
            try
            {
                if (GetExtendedTcpTable(buffer, ref size, false, af, TcpTableOwnerPidListener, 0) != 0) return 0;
                int rows = Marshal.ReadInt32(buffer);
                for (int i = 0; i < rows; i++)
                {
                    IntPtr row = IntPtr.Add(buffer, 4 + i * rowSize);
                    byte[] raw = new byte[4];
                    Marshal.Copy(IntPtr.Add(row, portOffset), raw, 0, 4);
                    int localPort = (raw[0] << 8) | raw[1];
                    if (localPort == port) return Marshal.ReadInt32(IntPtr.Add(row, pidOffset));
                }
                return 0;
            }
            finally
            {
                Marshal.FreeHGlobal(buffer);
            }
        }

        private static string ProcessName(int pid)
        {
            try { return Process.GetProcessById(pid).ProcessName + ".exe"; }
            catch (Exception) { return pid == 4 ? "System (http.sys / kernel)" : "unknown process"; }
        }

        private static string ProcessPath(int pid)
        {
            try
            {
                using (var searcher = new System.Management.ManagementObjectSearcher(
                    "SELECT ExecutablePath FROM Win32_Process WHERE ProcessId = " + pid))
                {
                    foreach (System.Management.ManagementObject mo in searcher.Get())
                    {
                        string path = Convert.ToString(mo["ExecutablePath"]);
                        if (!string.IsNullOrEmpty(path)) return path;
                    }
                }
            }
            catch (Exception) { }
            try { return Process.GetProcessById(pid).MainModule.FileName; }
            catch (Exception) { return ""; }
        }

        private static string CommandLine(int pid)
        {
            try
            {
                using (var searcher = new System.Management.ManagementObjectSearcher(
                    "SELECT CommandLine, ParentProcessId FROM Win32_Process WHERE ProcessId = " + pid))
                {
                    foreach (System.Management.ManagementObject mo in searcher.Get())
                        return Convert.ToString(mo["CommandLine"]) ?? "";
                }
            }
            catch (Exception) { }
            return "";
        }

        private static int ParentPid(int pid)
        {
            try
            {
                using (var searcher = new System.Management.ManagementObjectSearcher(
                    "SELECT ParentProcessId FROM Win32_Process WHERE ProcessId = " + pid))
                {
                    foreach (System.Management.ManagementObject mo in searcher.Get())
                        return Convert.ToInt32(mo["ParentProcessId"]);
                }
            }
            catch (Exception) { }
            return 0;
        }

        private static bool IsSameOrChild(int pid, int ancestor)
        {
            for (int i = 0, current = pid; i < 6 && current > 4; i++, current = ParentPid(current))
                if (current == ancestor) return true;
            return false;
        }

        private static bool IsAtlasProcess(int pid)
        {
            string name = ProcessName(pid);
            if (name.Equals("AtlasHcmApi.exe", StringComparison.OrdinalIgnoreCase)
                || name.Equals("AtlasWhatsApp.exe", StringComparison.OrdinalIgnoreCase)
                || name.Equals("AtlasOllama.exe", StringComparison.OrdinalIgnoreCase)
                || name.Equals("AtlasProbe.exe", StringComparison.OrdinalIgnoreCase))
                return true;
            string path = ProcessPath(pid);
            if (path.IndexOf("\\ATLAS HCM\\", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            string cmd = CommandLine(pid);
            if (cmd.IndexOf("airfare_management.api.main", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            if (cmd.IndexOf("evolution-api", StringComparison.OrdinalIgnoreCase) >= 0
                && path.IndexOf("ATLAS", StringComparison.OrdinalIgnoreCase) >= 0) return true;
            return cmd.IndexOf("airfare_management.setup", StringComparison.OrdinalIgnoreCase) >= 0
                && Regex.IsMatch(cmd, @"\sserve(\s|$)", RegexOptions.IgnoreCase);
        }

        // ---------------------------------------------------------------- SQL Server

        private static Result SqlCommand(Dictionary<string, string> opts)
        {
            var r = new Result();
            string server = Opt(opts, "server", "127.0.0.1").Trim();
            string instance = Opt(opts, "instance", "").Trim();
            string portText = Opt(opts, "port", "").Trim();
            string auth = Opt(opts, "auth", "windows").ToLowerInvariant();
            string database = Opt(opts, "database", "HCM_Airfare_Management").Trim();
            string user = Opt(opts, "user", "");
            string password = "";
            string pwFile = Opt(opts, "password-file", "");
            if (pwFile.Length > 0 && File.Exists(pwFile))
            {
                password = File.ReadAllText(pwFile).TrimEnd('\r', '\n');
                try { File.Delete(pwFile); } catch (Exception) { }
            }
            if (database.Length == 0 || database.Length > 128 || database.IndexOfAny(new[] { '[', ']', ';', '\'' }) >= 0)
                return r.Fail("E500", "Enter a database name without [ ] ; or ' characters.");
            if (SystemDatabases.Contains(database))
                return r.Fail("E305", database + " is a SQL Server system database. Choose another name.");

            int port = 0;
            bool namedPipeOnly = server.StartsWith("(localdb)", StringComparison.OrdinalIgnoreCase);
            if (portText.Length > 0 && (!int.TryParse(portText, out port) || port < 1 || port > 65535))
                return r.Fail("E500", "Enter a port between 1 and 65535.");
            if (!namedPipeOnly && port > 0)
            {
                r.Set("tcp", server + ":" + port);
                string tcpError = TcpReachable(server, port, 3000);
                if (tcpError != null)
                    return r.Fail("E301", "Nothing is listening on " + server + ":" + port + " (" + tcpError + "). Is SQL Server running with TCP/IP enabled?");
            }

            var csb = new SqlConnectionStringBuilder();
            string dataSource = server;
            if (instance.Length > 0 && port == 0) dataSource += "\\" + instance;
            if (port > 0 && !namedPipeOnly) dataSource = "tcp:" + server + "," + port;
            csb.DataSource = dataSource;
            csb.InitialCatalog = "master";
            csb.ConnectTimeout = 10;
            csb.Encrypt = Opt(opts, "encrypt", "1") == "1";
            csb.TrustServerCertificate = Opt(opts, "trust", "1") == "1";
            csb.ApplicationName = "ATLAS HCM Setup";
            if (auth == "sql")
            {
                if (user.Length == 0) return r.Fail("E302", "Enter the SQL login name.");
                csb.UserID = user;
                csb.Password = password;
            }
            else csb.IntegratedSecurity = true;
            r.Set("data_source", dataSource).Set("auth", auth).Set("database", database);

            try
            {
                using (var conn = new SqlConnection(csb.ConnectionString))
                {
                    conn.Open();
                    string version, edition, login;
                    bool sysadmin, dbcreator, exists;
                    using (var cmd = new SqlCommand(
                        "SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)), CAST(SERVERPROPERTY('Edition') AS nvarchar(128)), " +
                        "SUSER_SNAME(), ISNULL(IS_SRVROLEMEMBER('sysadmin'),0), ISNULL(IS_SRVROLEMEMBER('dbcreator'),0), " +
                        "CASE WHEN DB_ID(@db) IS NULL THEN 0 ELSE 1 END", conn))
                    {
                        cmd.Parameters.AddWithValue("@db", database);
                        using (var rd = cmd.ExecuteReader())
                        {
                            rd.Read();
                            version = rd.GetString(0);
                            edition = rd.GetString(1);
                            login = rd.GetString(2);
                            sysadmin = rd.GetInt32(3) == 1;
                            dbcreator = rd.GetInt32(4) == 1;
                            exists = rd.GetInt32(5) == 1;
                        }
                    }
                    int major = int.Parse(version.Split('.')[0], CultureInfo.InvariantCulture);
                    r.Set("version", version).Set("edition", edition).Set("login", login)
                     .Set("sysadmin", sysadmin ? 1 : 0).Set("dbcreator", dbcreator ? 1 : 0).Set("database_exists", exists ? 1 : 0);
                    if (major < 13) return r.Fail("E306", "SQL Server " + version + " is older than SQL Server 2016 (13.x).");

                    if (!exists)
                    {
                        if (!sysadmin && !dbcreator)
                            return r.Fail("E303", "Login " + login + " cannot create databases. Grant it the dbcreator role or use another login.");
                        return r.Set("db_state", "missing").Set("message", "Connected to SQL Server " + version + ". Database " + database + " will be created.");
                    }

                    conn.ChangeDatabase(database);
                    int tables, owner;
                    string revision = "";
                    long employees = -1;
                    using (var cmd = new SqlCommand(
                        "SELECT (SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped = 0), ISNULL(IS_ROLEMEMBER('db_owner'),0)", conn))
                    using (var rd = cmd.ExecuteReader())
                    {
                        rd.Read();
                        tables = rd.GetInt32(0);
                        owner = rd.GetInt32(1);
                    }
                    bool hasAlembic = TableExists(conn, "alembic_version");
                    bool hasMarkers = TableExists(conn, "employees") && TableExists(conn, "users") && TableExists(conn, "companies");
                    if (hasAlembic)
                    {
                        using (var cmd = new SqlCommand("SELECT TOP 1 version_num FROM dbo.alembic_version", conn))
                            revision = Convert.ToString(cmd.ExecuteScalar()) ?? "";
                    }
                    if (hasMarkers)
                    {
                        using (var cmd = new SqlCommand("SELECT COUNT_BIG(*) FROM dbo.employees", conn))
                            employees = Convert.ToInt64(cmd.ExecuteScalar());
                    }
                    r.Set("tables", tables).Set("db_owner", owner == 1 || sysadmin ? 1 : 0).Set("revision", revision).Set("employees", employees);
                    if (owner != 1 && !sysadmin)
                        return r.Fail("E303", "Login " + login + " is not db_owner of " + database + ".");
                    if (tables == 0)
                        return r.Set("db_state", "empty").Set("message", "Connected. Database " + database + " is empty and will be set up.");
                    if (hasAlembic)
                        return r.Set("db_state", "atlas").Set("message", "Existing ATLAS database found (schema " + revision + ", " + employees + " employees). It will be upgraded, not replaced.");
                    if (hasMarkers)
                        return r.Set("db_state", "atlas-unversioned").Fail("E307", "Database " + database + " has ATLAS tables but no migration history; it needs a manual baseline.");
                    return r.Set("db_state", "foreign").Fail("E305", "Database " + database + " contains " + tables + " tables from another application. Choose another name.");
                }
            }
            catch (SqlException ex)
            {
                if (ex.Number == 18456 || ex.Number == 18452)
                    return r.Fail("E302", "Login failed for " + (auth == "sql" ? user : Environment.UserDomainName + "\\" + Environment.UserName + " (Windows authentication)") + ". Check the user and password or switch authentication.");
                if (ex.Number == 4060) return r.Fail("E303", "The login cannot open database " + database + ".");
                return r.Fail("E301", "Cannot connect to SQL Server: " + ex.Message);
            }
        }

        private static bool TableExists(SqlConnection conn, string name)
        {
            using (var cmd = new SqlCommand("SELECT CASE WHEN OBJECT_ID(@n, 'U') IS NULL THEN 0 ELSE 1 END", conn))
            {
                cmd.Parameters.AddWithValue("@n", "dbo." + name);
                return Convert.ToInt32(cmd.ExecuteScalar()) == 1;
            }
        }

        private static string TcpReachable(string host, int port, int timeoutMs)
        {
            try
            {
                using (var client = new TcpClient())
                {
                    var task = client.ConnectAsync(host, port);
                    if (!task.Wait(timeoutMs)) return "timed out";
                    return client.Connected ? null : "refused";
                }
            }
            catch (AggregateException ex)
            {
                return ex.InnerException != null ? ex.InnerException.Message : ex.Message;
            }
            catch (Exception ex)
            {
                return ex.Message;
            }
        }

        private static Result SqlInstances()
        {
            var r = new Result();
            var found = new List<string>();
            using (var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            using (var names = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL"))
            {
                if (names != null)
                {
                    foreach (string instance in names.GetValueNames())
                    {
                        string id = Convert.ToString(names.GetValue(instance));
                        string port = "";
                        using (var ipAll = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Microsoft SQL Server\" + id + @"\MSSQLServer\SuperSocketNetLib\Tcp\IPAll"))
                        {
                            if (ipAll != null)
                            {
                                port = Convert.ToString(ipAll.GetValue("TcpPort")) ?? "";
                                if (port.Length == 0) port = Convert.ToString(ipAll.GetValue("TcpDynamicPorts")) ?? "";
                            }
                        }
                        bool tcpEnabled = false;
                        using (var tcp = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Microsoft SQL Server\" + id + @"\MSSQLServer\SuperSocketNetLib\Tcp"))
                        {
                            if (tcp != null) tcpEnabled = Convert.ToInt32(tcp.GetValue("Enabled", 0)) == 1;
                        }
                        found.Add(instance + ":" + port + ":" + (tcpEnabled ? "tcp" : "notcp"));
                    }
                }
            }
            r.Set("count", found.Count).Set("instances", string.Join(";", found.ToArray()));
            return r.Set("message", found.Count == 0 ? "No local SQL Server instance found." : found.Count + " local instance(s) found.");
        }

        // ---------------------------------------------------------------- signatures / manifest

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct WinTrustFileInfo
        {
            public uint cbStruct;
            public string pcwszFilePath;
            public IntPtr hFile;
            public IntPtr pgKnownSubject;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct WinTrustData
        {
            public uint cbStruct;
            public IntPtr pPolicyCallbackData;
            public IntPtr pSIPClientData;
            public uint dwUIChoice;
            public uint fdwRevocationChecks;
            public uint dwUnionChoice;
            public IntPtr pFile;
            public uint dwStateAction;
            public IntPtr hWVTStateData;
            public IntPtr pwszURLReference;
            public uint dwProvFlags;
            public uint dwUIContext;
            public IntPtr pSignatureSettings;
        }

        [DllImport("wintrust.dll", CharSet = CharSet.Unicode)]
        private static extern int WinVerifyTrust(IntPtr hwnd, ref Guid action, ref WinTrustData data);

        private static Result VerifySignature(List<string> positional, Dictionary<string, string> opts)
        {
            var r = new Result();
            if (positional.Count < 2 || !File.Exists(positional[1])) return r.Fail("E102", "File to verify was not found.");
            string path = Path.GetFullPath(positional[1]);
            string subject = Opt(opts, "subject", "Microsoft Corporation");
            r.Set("file", path).Set("sha256", Sha256(path));

            var fileInfo = new WinTrustFileInfo { cbStruct = (uint)Marshal.SizeOf(typeof(WinTrustFileInfo)), pcwszFilePath = path };
            IntPtr pFile = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(WinTrustFileInfo)));
            try
            {
                Marshal.StructureToPtr(fileInfo, pFile, false);
                var data = new WinTrustData
                {
                    cbStruct = (uint)Marshal.SizeOf(typeof(WinTrustData)),
                    dwUIChoice = 2,              // WTD_UI_NONE
                    fdwRevocationChecks = 0,     // WTD_REVOKE_NONE (offline installs)
                    dwUnionChoice = 1,           // WTD_CHOICE_FILE
                    pFile = pFile,
                    dwProvFlags = 0x00000080,    // WTD_REVOCATION_CHECK_NONE
                };
                var action = new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE"); // WINTRUST_ACTION_GENERIC_VERIFY_V2
                int status = WinVerifyTrust(IntPtr.Zero, ref action, ref data);
                r.Set("trust_status", "0x" + status.ToString("X8"));
                if (status != 0) return r.Fail("E102", "The file has no valid Authenticode signature (status 0x" + status.ToString("X8") + ").");
            }
            finally
            {
                Marshal.FreeHGlobal(pFile);
            }

            string signer;
            try { signer = new X509Certificate2(X509Certificate.CreateFromSignedFile(path)).GetNameInfo(X509NameType.SimpleName, false); }
            catch (Exception ex) { return r.Fail("E102", "Signer certificate unreadable: " + ex.Message); }
            string org;
            try { org = OrganizationOf(new X509Certificate2(X509Certificate.CreateFromSignedFile(path)).Subject); }
            catch (Exception) { org = ""; }
            r.Set("signer", signer).Set("organization", org);
            if (!string.Equals(org, subject, StringComparison.OrdinalIgnoreCase) && !string.Equals(signer, subject, StringComparison.OrdinalIgnoreCase))
                return r.Fail("E102", "Signed by \"" + (org.Length > 0 ? org : signer) + "\", expected \"" + subject + "\".");
            return r.Set("message", "Valid signature from " + subject + ".");
        }

        private static string OrganizationOf(string distinguishedName)
        {
            var m = Regex.Match(distinguishedName, @"(?:^|,\s*)O=(""[^""]+""|[^,]+)");
            return m.Success ? m.Groups[1].Value.Trim('"') : "";
        }

        private static string Sha256(string path)
        {
            using (var sha = SHA256.Create())
            using (var stream = File.OpenRead(path))
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }

        private static HashSet<string> ManifestPaths(string manifestText)
        {
            var set = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (Match m in Regex.Matches(manifestText,
                "\\{\\s*\"path\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"\\s*,\\s*\"size\"\\s*:\\s*(\\d+)\\s*,\\s*\"sha256\"\\s*:\\s*\"([0-9a-f]{64})\""))
                set.Add(Regex.Unescape(m.Groups[1].Value).Replace('\\', '/'));
            return set;
        }

        private static Result VerifyManifest(List<string> positional)
        {
            var r = new Result();
            if (positional.Count < 2) return r.Fail("E500", "Usage: verify-manifest <installDir>");
            string root = positional[1];
            string manifest = Path.Combine(root, "install-manifest.json");
            if (!File.Exists(manifest)) return r.Fail("E203", "install-manifest.json is missing.");
            string text = File.ReadAllText(manifest);
            var matches = Regex.Matches(text, "\\{\\s*\"path\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"\\s*,\\s*\"size\"\\s*:\\s*(\\d+)\\s*,\\s*\"sha256\"\\s*:\\s*\"([0-9a-f]{64})\"");
            var bad = new List<string>();
            foreach (Match m in matches)
            {
                string rel = Regex.Unescape(m.Groups[1].Value);
                string full = Path.Combine(root, rel.Replace('/', '\\'));
                var fi = new FileInfo(full);
                if (!fi.Exists || fi.Length != long.Parse(m.Groups[2].Value) || Sha256(full) != m.Groups[3].Value)
                {
                    bad.Add(rel);
                    if (bad.Count >= 25) break;
                }
            }
            r.Set("files", matches.Count).Set("bad_count", bad.Count).Set("bad", string.Join(";", bad.ToArray()));
            if (matches.Count == 0) return r.Fail("E203", "install-manifest.json lists no files.");
            if (bad.Count > 0) return r.Fail("E203", bad.Count + " installed file(s) are missing or changed, e.g. " + bad[0] + ".");
            return r.Set("message", "All " + matches.Count + " installed files match the manifest.");
        }

        /// <summary>
        /// Delete program files under InstallDir that are not in the new manifest.
        /// Never touches DataDir. Keeps setup\, install-manifest.json, shortcut, and --keep prefixes
        /// (e.g. evolution-api when the WhatsApp component is installed).
        /// </summary>
        private static Result CleanupOrphans(List<string> positional, Dictionary<string, string> opts)
        {
            var r = new Result();
            if (positional.Count < 2) return r.Fail("E500", "Usage: cleanup-orphans <installDir> [--keep prefix]...");
            string root = Path.GetFullPath(positional[1]).TrimEnd('\\');
            if (!Directory.Exists(root)) return r.Fail("E201", "Install directory not found: " + root);

            // Safety: refuse if this looks like a DataDir (no runtime, has config\.env + attachments).
            bool hasRuntime = Directory.Exists(Path.Combine(root, "runtime"));
            bool looksLikeData = File.Exists(Path.Combine(root, "config", ".env"))
                && Directory.Exists(Path.Combine(root, "attachments"))
                && !hasRuntime;
            if (looksLikeData)
                return r.Fail("E201", "Refusing cleanup: path looks like a DataDir (user data). Data is never deleted.");

            string manifest = Path.Combine(root, "install-manifest.json");
            if (!File.Exists(manifest)) return r.Fail("E203", "install-manifest.json is missing; cannot diff orphans.");
            var keepers = ManifestPaths(File.ReadAllText(manifest));
            keepers.Add("install-manifest.json");
            keepers.Add("ATLAS HCM.url");

            var keepPrefixes = new List<string> { "setup/" };
            // --keep may appear multiple times; Parse only keeps last. Also accept comma list.
            string keepOpt;
            if (opts.TryGetValue("keep", out keepOpt) && !string.IsNullOrEmpty(keepOpt))
            {
                foreach (string part in keepOpt.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    string p = part.Trim().Replace('\\', '/').Trim('/');
                    if (p.Length > 0) keepPrefixes.Add(p + "/");
                }
            }
            // Always keep optional component trees when present on disk and selected via flags;
            // if evolution-api exists but was not in --keep, still preserve instances + .env (user/session data).
            if (Directory.Exists(Path.Combine(root, "evolution-api")))
            {
                keepPrefixes.Add("evolution-api/");
            }
            if (Directory.Exists(Path.Combine(root, "docker")))
                keepPrefixes.Add("docker/");
            if (Directory.Exists(Path.Combine(root, "ollama")))
                keepPrefixes.Add("ollama/");

            bool dryRun = opts.ContainsKey("dry-run");
            var deleted = new List<string>();
            var failed = new List<string>();
            foreach (string full in Directory.GetFiles(root, "*", SearchOption.AllDirectories))
            {
                string rel = full.Substring(root.Length).TrimStart('\\', '/').Replace('\\', '/');
                if (keepers.Contains(rel)) continue;
                bool kept = false;
                foreach (string prefix in keepPrefixes)
                    if (rel.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) { kept = true; break; }
                if (kept) continue;
                // Only purge under known program trees — never random root junk the admin added.
                if (!(rel.StartsWith("runtime/", StringComparison.OrdinalIgnoreCase)
                    || rel.StartsWith("app/", StringComparison.OrdinalIgnoreCase)
                    || rel.StartsWith("bin/", StringComparison.OrdinalIgnoreCase)))
                    continue;
                try
                {
                    if (!dryRun) File.Delete(full);
                    deleted.Add(rel);
                }
                catch (Exception ex)
                {
                    failed.Add(rel + " (" + ex.Message + ")");
                }
            }

            // Remove empty dirs under runtime/app/bin (bottom-up).
            if (!dryRun)
            {
                foreach (string tree in new[] { "runtime", "app", "bin" })
                {
                    string baseDir = Path.Combine(root, tree);
                    if (!Directory.Exists(baseDir)) continue;
                    foreach (string dir in Directory.GetDirectories(baseDir, "*", SearchOption.AllDirectories)
                        .OrderByDescending(d => d.Length))
                    {
                        try
                        {
                            if (Directory.GetFileSystemEntries(dir).Length == 0)
                                Directory.Delete(dir, false);
                        }
                        catch (Exception) { }
                    }
                }
            }

            r.Set("deleted_count", deleted.Count)
                .Set("failed_count", failed.Count)
                .Set("dry_run", dryRun ? 1 : 0)
                .Set("deleted", string.Join(";", deleted.Take(40).ToArray()))
                .Set("failed", string.Join(";", failed.Take(10).ToArray()));
            if (failed.Count > 0 && deleted.Count == 0)
                return r.Fail("E201", "Could not delete orphan files (locked?): " + failed[0]);
            return r.Set("message",
                (dryRun ? "Would delete " : "Deleted ") + deleted.Count + " orphan program file(s) not in the new manifest; user DataDir untouched.");
        }

        private static Result PendingReboot()
        {
            var r = new Result();
            var reasons = new List<string>();
            using (var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
            {
                using (var k = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"))
                    if (k != null) reasons.Add("Windows servicing");
                using (var k = hklm.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"))
                    if (k != null) reasons.Add("Windows Update");
                using (var k = hklm.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Session Manager"))
                    if (k != null && k.GetValue("PendingFileRenameOperations") != null) reasons.Add("pending file renames");
            }
            r.Set("pending", reasons.Count > 0 ? 1 : 0).Set("reasons", string.Join(", ", reasons.ToArray()));
            return r.Set("message", reasons.Count > 0 ? "A restart is pending (" + string.Join(", ", reasons.ToArray()) + ")." : "No restart pending.");
        }
    }
}
