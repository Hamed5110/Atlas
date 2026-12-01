# Red Team — System Audit, Cleanup & Optimization Plan

**Date:** 2026-09-13  
**Scope:** `C:\Airfare_Allowance` (UI monorepo) + `C:\HCM Airfare` (runtime API)  
**Status:** Inventory complete · cleanup phases authorized via Architecture Blueprint

**Canonical structure:** [APPLICATION_ARCHITECTURE_BLUEPRINT.md](./APPLICATION_ARCHITECTURE_BLUEPRINT.md)  
Also open the live canvas: `canvases/RedTeam-System-Audit-Cleanup-Plan.canvas.tsx`

---

## 1. Safety & Validation Protocol

| Step | Rule |
|------|------|
| 1 | **Classify** every path: `KEEP` / `LEGACY` / `ARCHIVE` / `DELETE-CANDIDATE` |
| 2 | **Prove** unused: no imports, no CI, no `web_dist_next` / start scripts reference |
| 3 | **V&V green:** relevant `scripts/verify_*_redteam_vv.py` exit 0 |
| 4 | **Human confirm** before any irreversible delete |
| 5 | Prefer **quarantine** (`_quarantine/YYYYMMDD/…`) for 7 days before hard delete |
| 6 | **Never:** DROP/ALTER MSSQL schema, `git push --force`, wipe `.venv` without rebuild plan |

**Logic:** allow delete only when risk ≤ Low **and** proof + V&V + human gate.  
**Algorithm:** inventory → classify → V&V → quarantine → soak → delete.

---

## 2. System Inventory & Mapping

### 2.1 File breakdown (vendor excluded)

Exclude: `node_modules`, `.venv`, `.next`, `out`, `web_dist*`, `evolution-api`, `__pycache__`, `.pdf_runtime`, `var`

| Area | Approx. files | Python | TS/TSX | SQL | PS1 | Notes |
|------|---------------|--------|--------|-----|-----|--------|
| **HCM Airfare** (runtime) | **458** | 194 | ~55 | 10 | 8 | Primary system — **KEEP** |
| **Airfare_Allowance** (monorepo) | **5,413** | 616 | ~313 | 247 | 523 | Inflated by docs/installer/legacy |
| atlas-next source (UI) | subset | — | ~131+.ts | — | — | Deploys to HCM `web_dist_next` |

### 2.2 Applications & repositories

| App / tree | Purpose | Status |
|------------|---------|--------|
| **HCM Airfare** | FastAPI `:3389`, MSSQL, allocation, PDF, WhatsApp BFF, Local AI | **ACTIVE** |
| **atlas-next** | Production Next UI → `web_dist_next` | **ACTIVE** |
| **Evolution API** | WhatsApp `:8080` | **ACTIVE** |
| atlas-hcm-next | Older Next UI | LEGACY? |
| atlas-platform | apps/api + web monorepo | LEGACY? |
| atlas-greenfield-core | Experimental core | LEGACY? |
| atlas-python-core (+3388) | Alternate Python cores | LEGACY? |
| installer / `.wix` / redist | MSI / desktop packaging | ARCHIVE? |
| `unwanted/`, `tmp*`, `.pdf_runtime/` | Staging / temp / Chrome profiles | **DELETE-CANDIDATE** |

### 2.3 Dependency audit

| Stack | Count | Notes |
|-------|------:|-------|
| HCM runtime (`pyproject` main) | **18** | fastapi, sqlalchemy, pyodbc, celery, reportlab, … |
| HCM optional `dev` | **14** | pytest, ruff, mypy, bandit, … |
| HCM optional `ml` | **5** | pandas, sklearn, transformers — install only if needed |
| HCM optional `test` | **4** | playwright, locust, … |
| atlas-next runtime | **12** | next, react, tanstack-query, zod, … |
| atlas-next dev | **5** | typescript, types, tailwind |
| **Core declared (approx.)** | **~58** | Plus nested package.json under legacy apps (not required for :3389) |

Red Team scripts (Allowance): **9+** `verify_*redteam*.py` · HCM scripts folder: **~34** files.

---

## 3. Codebase Consolidation (plan only)

### Phase roadmap

0. **Safety gate** — no delete without V&V + human confirm  
1. **Evidence freeze** — tag baseline; keep `test-reports/redteam-evidence/`  
2. **Soft quarantine** — move `unwanted/`, `tmp*`, `.pdf_runtime/` → `_quarantine/YYYYMMDD/`  
3. **Legacy decision** — product owner signs off atlas-hcm-next / platform / greenfield  
4. **Script consolidate** — thin wrappers around `verify_master_redteam_vv.py`  
5. **Local AI go-live** — train + curriculum (below)

### Golden path (do not break)

```
atlas-next build → HCM web_dist_next
       ↕
HCM Airfare API :3389  ↔  MSSQL
       ↕
Evolution WhatsApp :8080
       ↕
Local AI (ai_learning_events + Ollama + optional online)
```

### Merge targets (after gate)

| Target | Action |
|--------|--------|
| Duplicate verify helpers | Keep one master; wrappers call it |
| Dual UI trees (atlas-next vs atlas-hcm-next) | Single UI: **atlas-next** |
| Docs sprawl | Keep operational runbooks; archive historical Red Team dumps |

---

## 4. Local AI — clean operational workflow

### Logic

- Prefer **local** knowledge (`ai_learning_events` / BM25) first.  
- **Online** research only when enabled; require citations.  
- TRUE MODE: refuse prompt injection; no unsupervised schema changes.

### Algorithm

1. API live on `:3389`; Evolution on `:8080` if WhatsApp needed.  
2. Configure `AIRFARE_AI_OLLAMA_*` (enabled, base URL, model).  
3. Train: Admin → **AI Insights** → train **or** `POST /v1/ai/support/train`.  
4. Confirm `knowledge_version` matches `product_knowledge.py`.  
5. Run curriculum quizzes: `docs/LOCAL_AI_LEARNING_CURRICULUM.md`.  
6. Re-train after any product/WhatsApp/allocation knowledge change.  
7. Fail-closed: P0 Red Team FAIL → do not claim AI ready.

### Operator checklist

- [ ] `/health` OK  
- [ ] Train returns upserts  
- [ ] Quiz: logic vs algorithm  
- [ ] Quiz: Issue → PDF → sendMedia (raw base64)  
- [ ] Optional: online research returns citations  

---

## 5. Execution status

Phases P0–P5 are defined in [APPLICATION_ARCHITECTURE_BLUEPRINT.md](./APPLICATION_ARCHITECTURE_BLUEPRINT.md) §7.  
Safety protocol (§1) still applies: quarantine → 7-day soak → delete; no schema DROP as cleanup.
