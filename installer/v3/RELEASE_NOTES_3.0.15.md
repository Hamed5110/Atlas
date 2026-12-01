# ATLAS HCM 3.0.15 — full installer (keep-data upgrade)

## Why

Other-machine reinstall/upgrade left stale program files; ports could block start;
app version was stuck at 1.0.0 / 0.1.0. This release is the full EXE with smart
upgrade: **delete old program files, keep all user data**.

## Changes

- App + installer version **3.0.15** (`/health`, sidebar `v3.0.15`, `.env` `AIRFARE_APP_VERSION`,
  `app\VERSION`, Inno `AppVersion`).
- **AtlasProbe `cleanup-orphans`:** manifest-diff delete under `{app}\runtime|app|bin` only;
  refuses DataDir; keeps evolution-api / setup / WhatsApp session trees.
- **S04:** orphan cleanup on upgrade/repair/adopt before verify-manifest.
- **DataDir discovery:** reuse `D:\ATLAS-HCM-Data` or `%ProgramData%\ATLAS HCM` when `.env` exists.
- Port preflight: owner path, foreign vs ours, never kill foreign.
- Docs: `INSTALLER_UPGRADE_PORTS.md`.

## Upgrade (any machine)

1. Run `ATLAS-HCM-Setup-3.0.15-x64.exe` **over** the previous install (same AppId).
2. Do **not** uninstall first.
3. DataDir + MSSQL + attachments + `.env` secrets are kept.
4. Stale program files not in the new manifest are removed and logged.

## Ports

| Port | Role |
|---|---|
| **3389** | HCM API + UI |
| **8080** | Evolution WhatsApp HTTP (configurable) |
