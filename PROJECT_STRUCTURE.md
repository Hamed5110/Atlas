# ATLAS Project Structure

**Canonical blueprint:** [docs/APPLICATION_ARCHITECTURE_BLUEPRINT.md](docs/APPLICATION_ARCHITECTURE_BLUEPRINT.md)

**Runtime code map:** `C:\HCM Airfare\STRUCTURE.md` — directory purposes, key files, the one-database
rule (MSSQL `HCM_Airfare_Management` only) and where to add new code. Its paths are checked by
`tests/unit/test_structure_doc.py` in that repository.

## Golden path (production)

| Component | Path | Port / note |
|-----------|------|-------------|
| Runtime API | `C:\HCM Airfare` | **:3389** |
| Production UI | `atlas-next/` → HCM `interface/web_dist_next` | static export |
| WhatsApp | HCM `evolution-api` | **:8080** |
| Local AI | HCM `ai_agent/` + Ollama | train via `/v1/ai/support/train` |

Deploy: `scripts/health-check-3389.ps1` (build atlas-next → robocopy → gates).

## Active folders (this repo)

- `atlas-next/` — Production Next.js UI
- `scripts/` — Deploy + Red Team (`verify_master_redteam_vv.py` + thin wrappers)
- `tests/` — Playwright e2e against `:3389`
- `docs/` — Runbooks and architecture
- `database/`, `tools/`, `extensions/` — SQL / deploy / portal extension
- `_quarantine/` — Soft-delete soak (do not hard-delete until soak ends)
- `_archive/legacy/` — Former parallel apps (atlas-hcm-next, platform, cores, …)

## Retired from golden path

Do **not** start these for production work:

- Legacy Node `:3355` / `server.js` / `start-atlas.ps1`
- Archived trees under `_archive/legacy/`

## Red Team

```powershell
py -3 .\scripts\verify_master_redteam_vv.py --skip-playwright --base http://127.0.0.1:3389
```

Sibling `verify_*_redteam_vv.py` scripts are thin wrappers that run the suite under `scripts/suites/`.
