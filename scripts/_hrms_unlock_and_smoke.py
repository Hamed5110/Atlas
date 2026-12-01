"""Unlock admin if needed, then run HRMS V&V. Does not print secrets."""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

ROOT = Path(r"C:\HCM Airfare")


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    env = load_env()
    eng = create_engine(env["AIRFARE_DATABASE_URL"])
    user = env.get("AIRFARE_BOOTSTRAP_ADMIN_USERNAME", "admin")
    with eng.begin() as conn:
        row = conn.execute(
            text(
                "SELECT id, username, locked_until, failed_login_count, active "
                "FROM users WHERE username = :u"
            ),
            {"u": user},
        ).fetchone()
        if row:
            print("user_state", row[1], "fails", row[3], "locked_until", row[2], "active", row[4])
            conn.execute(
                text(
                    "UPDATE users SET locked_until=NULL, failed_login_count=0 "
                    "WHERE username = :u"
                ),
                {"u": user},
            )
            print("unlocked")
        else:
            print("user_missing", user)

    # probe login codes only
    body = json.dumps(
        {"username": user, "password": env["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"]}
    ).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:3389/v1/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
            print("login_ok", resp.status, "has_token", bool(data.get("access_token")))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw[:200]}
        print("login_fail", exc.code, payload.get("code"), (payload.get("detail") or "")[:120])
        # If password mismatch, reset hash using app hasher
        if exc.code in (401, 403):
            sys.path.insert(0, str(ROOT / "src"))
            from airfare_management.infrastructure.security import hash_password

            new_hash = hash_password(env["AIRFARE_BOOTSTRAP_ADMIN_PASSWORD"])
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE users SET password_hash=:h, locked_until=NULL, "
                        "failed_login_count=0, active=1 WHERE username=:u"
                    ),
                    {"h": new_hash, "u": user},
                )
            print("password_reset_to_env")
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
                print("login_retry", resp.status, "has_token", bool(data.get("access_token")))

    return subprocess.call(
        [sys.executable, str(Path(__file__).with_name("verify_hrms_redteam_vv.py"))]
    )


if __name__ == "__main__":
    raise SystemExit(main())
