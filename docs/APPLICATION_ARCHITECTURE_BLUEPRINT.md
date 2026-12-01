# Application Architecture Blueprint

**Date:** 2026-09-13  
**Status:** Canonical structure map for the dual-repo golden path  
**Supersedes conflicting claims in:** `PROJECT_STRUCTURE.md` (legacy :3355 / atlas-hcm-next)

**Related:**
- [REDTEAM_SYSTEM_AUDIT_CLEANUP_OPTIMIZATION_PLAN.md](./REDTEAM_SYSTEM_AUDIT_CLEANUP_OPTIMIZATION_PLAN.md)
- [LOCAL_AI_LEARNING_CURRICULUM.md](./LOCAL_AI_LEARNING_CURRICULUM.md)
- [PROJECT_STRUCTURE.md](../PROJECT_STRUCTURE.md)
- HCM: `C:\HCM Airfare\docs\architecture.md`
- Layer gate: `C:\HCM Airfare\scripts\check_layer_imports.py`
- Hot-path ports: `C:\HCM Airfare\src\airfare_management\application\ports_hotpath.py`

---

## 1. Locked topology

| Repo | Role | Port |
|------|------|------|
| `C:\HCM Airfare` | Runtime API, PDF, WhatsApp BFF, Local AI, MSSQL | **:3389** |
| `C:\Airfare_Allowance` | Production UI (`atlas-next`), Red Team scripts, docs | build → `web_dist_next` |
| Evolution (vendored under HCM) | WhatsApp gateway | **:8080** |
| Ollama (optional host) | Local LLM | typically **:11434** |

**Do not merge** the two repos. **Single UI:** `atlas-next` only.

```
atlas-next build → C:\HCM Airfare\src\airfare_management\interface\web_dist_next
       ↕
HCM Airfare API :3389  ↔  MSSQL
       ↕
Evolution WhatsApp :8080
       ↕
Local AI (ai_learning_events + Ollama + optional cited online)
```

### Deploy algorithm

1. `cd C:\Airfare_Allowance\atlas-next` → `npm run build` (static export → `out/`).
2. `robocopy` `out\` → `C:\HCM Airfare\src\airfare_management\interface\web_dist_next` (`/MIR`).
3. Prefer `scripts\health-check-3389.ps1` (build + deploy + gates).
4. Serve via FastAPI static mount on `:3389` (not `npx serve`, not `:3355`).

---

## 2. Clean Architecture dependency rule

Dependencies point **inward**:

```
domain  ←  application  ←  infrastructure
                ↑
         adapters: api, desktop, whatsapp, ai_agent
```

| Layer | Allowed imports | Forbidden |
|-------|-----------------|-----------|
| `domain` | stdlib, local domain only | `application`, `infrastructure`, `api`, `whatsapp`, `ai_agent` |
| `application` | `domain`, ports in `contracts.py` | Direct `infrastructure.schema` / ORM (target state); never `api` |
| `infrastructure` | `domain`, `application.contracts` | `api` route handlers |
| `api` | all layers (composition root) | Business rules inline long-term |
| `whatsapp` / `ai_agent` | `config`, own package; wired by `api` | `domain` mutation without use cases |

**Gate script:** `C:\HCM Airfare\scripts\check_layer_imports.py` (fail on `domain` → infra/api).

---

## 3. HCM directory map (source of truth)

| Path | Responsibility |
|------|----------------|
| `src/airfare_management/domain/` | Pure entities + entitlement/loan math |
| `src/airfare_management/application/` | Use cases, documents, reporting, support learning |
| `src/airfare_management/infrastructure/` | SQLAlchemy, repos, policy, PDF/Excel, Celery, backup |
| `src/airfare_management/api/main.py` | Composition root: DI, exception handlers, SPA, bootstrap |
| `src/airfare_management/api/routers/` | Domain routers (thin transport) |
| `src/airfare_management/whatsapp/` | Evolution client, gates, templates |
| `src/airfare_management/ai_agent/` | Local AI Data Agent, SAA, Ollama, knowledge brain |
| `src/airfare_management/desktop/` | Optional PySide client |
| `src/airfare_management/interface/web_dist_next/` | **Artifact** — built SPA only |
| `migrations/`, `sql/`, `scripts/`, `tests/` | Schema, reference SQL, ops, tests |
| `evolution-api/` | Vendored third-party — not app domain |

### Route ownership matrix

| Domain | Target router | Key prefixes |
|--------|---------------|--------------|
| Reports | `routers/reports.py` | `/v1/reports/*` |
| Entitlement engine | `routers/entitlement.py` | `/v1/entitlement/*` |
| Finance GL | `routers/finance.py` | `/v1/finance/*` |
| WhatsApp admin | `routers/whatsapp.py` | `/v1/whatsapp/*` |
| AI / SAA / support | `routers/ai.py` | `/v1/ai/*` |
| Employees + import | `routers/employees.py` | `/v1/employees*` |
| Tickets + WA notify | `routers/tickets.py` | `/v1/tickets*` |
| Admin / audit / backups | `routers/admin.py` | `/v1/admin/*`, `/v1/audit` |
| Still in `main.py` (phase backlog) | — | auth, companies, lookups, OB, allocations, rates, loans, preferences, settings, attachments, ESS, documents, crystal, SPA |

---

## 4. Allowance directory map (UI + ops)

| Path | Class | Responsibility |
|------|-------|----------------|
| `atlas-next/` | **KEEP** | Production Next UI |
| `scripts/` | **KEEP** | Deploy + Red Team master harness |
| `tests/` | **KEEP** | Playwright e2e vs `:3389` |
| `docs/` | **KEEP** | Runbooks + this blueprint |
| `database/`, `tools/`, `extensions/` | **KEEP** | SQL / deploy / portal extension |
| `_quarantine/YYYYMMDD/` | Staging | Soft-delete soak (7 days) |
| `_archive/legacy/` | Archive | Former parallel apps (not runtime) |

### Legacy archive (moved off golden path)

- `atlas-hcm-next`, `atlas-platform`, `atlas-greenfield-core`
- `atlas-python-core`, `atlas-python-core-3388`
- Root `airfare_management/` scaffold (not the live HCM package)

### Quarantine first

- `unwanted/`, `tmp/`, `tmp-*`, `.pdf_runtime/`

---

## 5. Local AI workflow (adapter, not domain)

| Piece | Location |
|-------|----------|
| Ollama client | `ai_agent/local_llm.py` |
| Data agent / SAA | `smart_agent.py`, `smart_system_agent.py` |
| Knowledge | `product_knowledge.py`, `knowledge_brain.py`, table `ai_learning_events` |
| Support diagnose/train | `application/support.py` + `/v1/ai/support/*` |

**Operator algorithm**

1. API `/health` OK; configure `AIRFARE_AI_OLLAMA_*`.
2. Train: AI Insights UI or `POST /v1/ai/support/train`.
3. Confirm `knowledge_version`.
4. Curriculum quizzes: `docs/LOCAL_AI_LEARNING_CURRICULUM.md`.
5. Optional online research only when enabled and cited.
6. Re-train after product/WhatsApp/allocation knowledge changes.

---

## 6. Consolidation priorities

1. Split remaining `api/main.py` domains into routers (no behavior change).
2. Master Red Team: `scripts/verify_master_redteam_vv.py`; siblings are thin wrappers.
3. Fold AI thin re-exports into `travel_intelligence` public surface over time.
4. One allocation test suite under HCM `tests/unit/` (after V&V).
5. **Do not** merge entitlement math (`domain/services.py`) with MSSQL SPs in one pass — dual path documented only.

---

## 7. Phase checklist & Red Team gates

| Phase | Work | Status |
|-------|------|--------|
| **P0** | This blueprint + Red Team cross-links | **Done** |
| **P1** | Quarantine → `_quarantine/20260913/` | **Done** (soak to 2026-09-20) |
| **P2** | Extract `ai`, `employees`, `tickets`, `admin` routers | **Done** |
| **P3** | Legacy → `_archive/legacy/` | **Done** (soak before hard delete) |
| **P4** | `check_layer_imports.py` + `ports_hotpath.py` | **Done** (infra debt WARN) |
| **P5** | Suites under `scripts/suites/` + `PROJECT_STRUCTURE.md` | **Done** |

**Safety:** classify → prove unused → V&V → human gate → quarantine 7 days → delete. Never DROP/ALTER schema as cleanup.

---

## 8. Entitlement dual path (intentional)

| Path | Use |
|------|-----|
| `domain/services.py` | Allocation / residual opening-balance math (Python) |
| `infrastructure/mssql_entitlement.py` + `sql/` | SP wrappers / ledger when enabled |
| `infrastructure/entitlement_ledger.py` | Modern continuous entitlement API |

Parity changes require dedicated Red Team suites — not filesystem cleanup.
