from __future__ import annotations

import httpx
from airfare_management.config import get_settings

s = get_settings()
r = httpx.post(
    "http://127.0.0.1:3389/v1/auth/login",
    json={"username": s.bootstrap_admin_username, "password": s.bootstrap_admin_password},
    timeout=30,
)
print("login", r.status_code)
r.raise_for_status()
tok = r.json()["access_token"]
h = {"Authorization": f"Bearer {tok}"}
ins = httpx.get("http://127.0.0.1:3389/v1/dashboard/insights", headers=h, timeout=180)
print("insights", ins.status_code)
af = (ins.json().get("airfare") or {})
print("keys", sorted(af.keys()))
print("amount_balance", af.get("amount_balance"), "spend_ytd", af.get("spend_ytd"))
for path in (
    "/v1/reports/detail/airfare-amount-balance",
    "/v1/reports/data/airfare-amount-balance",
):
    rep = httpx.get(f"http://127.0.0.1:3389{path}", headers=h, timeout=180)
    print(path, rep.status_code)
    if rep.status_code != 200:
        print(rep.text[:240])
        continue
    body = rep.json()
    cols = body.get("columns") or []
    rows = body.get("rows") or []
    print("cols", cols)
    print("row_count", body.get("row_count") or len(rows))
    if rows and "Total Available Funds" in cols:
        idx = cols.index("Total Available Funds")
        total = sum(float(r[idx] or 0) for r in rows)
        print("sum_available", round(total, 3), "sample", rows[0][:6], "...", rows[0][idx])
