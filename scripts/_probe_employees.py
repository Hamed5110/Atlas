from pathlib import Path
import json
import urllib.request

env = {}
for line in Path(r"C:\HCM Airfare\.env").read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")

body = json.dumps(
    {
        "username": env.get("AIRFARE_BOOTSTRAP_ADMIN_USERNAME", "admin"),
        "password": env["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"],
    }
).encode()
req = urllib.request.Request(
    "http://127.0.0.1:3389/v1/auth/login",
    data=body,
    headers={"Content-Type": "application/json"},
    method="POST",
)
tok = json.loads(urllib.request.urlopen(req).read())["access_token"]
for path in (
    "/v1/employees?company_id=0001&limit=5",
    "/v1/employees?limit=5",
    "/v1/hrms/payroll-export?company_id=0001&format=json",
    "/v1/hrms/people-home?company_id=0001",
):
    r = urllib.request.Request(
        "http://127.0.0.1:3389" + path, headers={"Authorization": "Bearer " + tok}
    )
    raw = urllib.request.urlopen(r).read().decode()
    data = json.loads(raw)
    if isinstance(data, list):
        print(path, "LIST", len(data))
    elif isinstance(data, dict):
        keys = list(data.keys())[:10]
        extra = ""
        if "items" in data:
            extra = f" items={len(data['items'])}"
        if "rows" in data:
            extra = f" rows={len(data['rows'])}"
        if "headcount" in data:
            extra = f" headcount={data['headcount']}"
        print(path, "DICT", keys, extra)
    else:
        print(path, type(data))
