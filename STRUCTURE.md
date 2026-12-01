# Codebase Structure

ATLAS HCM Airfare: one FastAPI service on port 3389, one Microsoft SQL Server database
(`HCM_Airfare_Management`), a static Next.js web UI served by the same process, and an optional
PySide6 desktop client. The web UI source lives in a separate repository
(`C:\Airfare_Allowance\atlas-next`) and is built into `src/airfare_management/interface/web_dist_next/`.

Every path written in backticks below is checked by `tests/unit/test_structure_doc.py`; a renamed
or deleted file fails the test until this document is updated.

## Directory Layout

```text
C:\HCM Airfare
├── src/airfare_management/      # The application (one Python package)
│   ├── api/                     # FastAPI app, routers, request models, health
│   ├── domain/                  # Pure business rules (no database, no I/O)
│   ├── application/             # Use cases: reports, help library, time tracking, support
│   ├── infrastructure/          # MSSQL schema, sessions, backup, security, Celery tasks
│   ├── ai_agent/                # Local AI: LLM client, grounded answers, knowledge recall
│   ├── whatsapp/                # Evolution API client, delivery gates, event store
│   ├── setup/                   # Installer back end: config, provision, backup, repair, health
│   ├── desktop/                 # PySide6 desktop client
│   ├── tools/                   # Small developer utilities (render a late-alert PDF)
│   ├── interface/web_dist_next/ # Built web UI (copied from atlas-next/out; never edited here)
│   ├── templates/documents/     # Letter and document templates
│   └── config.py                # All settings (AIRFARE_* environment variables)
├── migrations/                  # Alembic migrations
├── sql/                         # MSSQL DDL, procedures and reporting views
├── docs/                        # Architecture, ADRs, runbooks, in-app help source
├── scripts/                     # Operator and V&V scripts (run by hand, never by the app)
├── tests/                       # unit, integration, api, db, property, load, e2e
├── evolution-api/               # WhatsApp gateway (third-party, Docker)
├── var/                         # Runtime files: document PDFs, backups, logs (not source)
├── web/                         # Legacy Vite shell (kept for reference; UI is atlas-next)
├── _archive/                    # Retired code, read-only
└── start-service.ps1            # Production start (scheduled task "HCM Airfare API 3389")
```

## Directory Purposes

**`src/airfare_management/api/`**
- Purpose: HTTP surface. Validates input, checks roles, calls application/domain code, maps errors.
- Contains: the app factory, feature routers, Pydantic request models.
- Key files: `src/airfare_management/api/main.py` (app factory and most endpoints),
  `src/airfare_management/api/routers/` (ai, employees, tickets, reports, whatsapp, ...),
  `src/airfare_management/api/error_taxonomy.py`, `src/airfare_management/api/health.py`.

**`src/airfare_management/domain/`**
- Purpose: entitlement, allocation and attendance rules that need no database.
- Key files: `src/airfare_management/domain/services.py`, `src/airfare_management/domain/models.py`,
  `src/airfare_management/domain/enums.py`, `src/airfare_management/domain/time_attendance.py`.
- Rule: imports nothing from application, infrastructure, api, whatsapp, ai_agent or desktop
  (enforced by `scripts/check_layer_imports.py`).

**`src/airfare_management/application/`**
- Purpose: use cases that combine domain rules with storage.
- Key files: `src/airfare_management/application/use_cases.py`,
  `src/airfare_management/application/reporting.py`, `src/airfare_management/application/report_templates.py`,
  `src/airfare_management/application/help_knowledge.py` (help library sync and guide sections),
  `src/airfare_management/application/support.py` (diagnostics, repairs, learning feedback),
  `src/airfare_management/application/time_tracking_service.py`,
  `src/airfare_management/application/tt_scheduler.py` (biometric sync and late-alert cycles).
- Rule: never imports the api or desktop layers.

**`src/airfare_management/infrastructure/`**
- Purpose: everything that touches MSSQL or the operating system.
- Key files: `src/airfare_management/infrastructure/schema.py` (main tables),
  `src/airfare_management/infrastructure/database.py` (engine, sessions, audit hook),
  `src/airfare_management/infrastructure/ops_store_schema.py` (help chunks, WhatsApp log, repair KB),
  `src/airfare_management/infrastructure/time_tracking_schema.py`,
  `src/airfare_management/infrastructure/backup.py`, `src/airfare_management/infrastructure/security.py`,
  `src/airfare_management/infrastructure/tasks.py` (Celery worker entry point).

**`src/airfare_management/ai_agent/`**
- Purpose: on-premise AI. Ollama first; cloud providers only when explicitly configured.
- Key files: `src/airfare_management/ai_agent/local_llm.py` (providers and fallbacks),
  `src/airfare_management/ai_agent/grounded.py` (Help answers, answer rating, knowledge gaps),
  `src/airfare_management/ai_agent/knowledge_brain.py` (BM25 recall over help, schema and learning),
  `src/airfare_management/ai_agent/sql_gate.py` (read-only SQL guard),
  `src/airfare_management/ai_agent/smart_system_agent.py` (MSSQL baseline, human-gated proposals),
  `src/airfare_management/ai_agent/web_research.py` (sends the question only, never HCM data).

**`src/airfare_management/whatsapp/`**
- Purpose: outbound WhatsApp through Evolution API on port 8080.
- Key files: `src/airfare_management/whatsapp/client.py`, `src/airfare_management/whatsapp/gates.py`
  (PDF/image only, never Excel), `src/airfare_management/whatsapp/events.py` (event log and outbox in MSSQL),
  `src/airfare_management/whatsapp/nonce.py` (button nonces in MSSQL, single use).

**`src/airfare_management/setup/`**
- Purpose: everything the Windows installer runs (`python -m airfare_management.setup <command>`).
- Key files: `src/airfare_management/setup/cli.py` (commands and exit codes),
  `src/airfare_management/setup/provision.py` (database checks, migrations, SQL scripts, backup),
  `src/airfare_management/setup/repair.py` (error catalog and repair plan),
  `src/airfare_management/setup/health.py`.

**`docs/`**
- Key files: `docs/help/ATLAS_HCM_User_Guide.md` (source of the in-app Help & Guide; synced into
  MSSQL at every start), `docs/architecture.md`, `docs/adr/`, `docs/runbooks/`.

**`tests/`**
- `tests/unit/`: fast tests on in-memory SQLite (`AIRFARE_ALLOW_SQLITE_MEMORY=1`), no network.
- `tests/integration/`: multi-module flows. `tests/api/`, `tests/db/`: checks against the live
  service and MSSQL. `tests/property/`, `tests/load/`: Hypothesis and Locust.
- `tests/e2e/`: Playwright against the live UI; every spec mocks writes so live data is untouched.
- Key files: `tests/conftest.py`, `tests/run_all.bat`, `tests/e2e/playwright.config.ts`.

## Key File Locations

**Entry points**

| What | File |
| --- | --- |
| API (uvicorn) | `src/airfare_management/api/main.py` |
| Production start / restart | `start-service.ps1`, `restart-service.ps1` |
| WhatsApp gateway | `start-evolution.ps1` |
| Celery worker | `start-worker.ps1`, `src/airfare_management/infrastructure/tasks.py` |
| Desktop client | `start-desktop.ps1`, `src/airfare_management/desktop/main.py` |
| Scheduled backup | `start-backup.ps1` |

**Configuration**

| What | File |
| --- | --- |
| Settings (all `AIRFARE_*` variables) | `src/airfare_management/config.py` |
| Settings template (the real `.env` is never committed) | `.env.example` |
| Python package and tools | `pyproject.toml` |
| Migrations | `alembic.ini`, `migrations/versions/` |
| CI | `.github/workflows/ci.yml` |

**Scripts**

| What | File |
| --- | --- |
| Layer import gate | `scripts/check_layer_imports.py` |
| Local AI setup | `scripts/Setup-LocalOllama.ps1` |
| Local verification | `scripts/verify-local.ps1` |

Scripts that need the database read the connection from settings (`.env`); scripts that sign in
read `VV_USERNAME` / `VV_PASSWORD` from the environment. No script contains credentials.

## One Database

All application data lives in MSSQL `HCM_Airfare_Management`: employees, entitlement, tickets,
loans, finance, ESS requests and their history, attachments (bytes included), report templates,
user preferences (theme and language), the WhatsApp queue and event log, the time-tracking repair
knowledge, the help library and AI learning (`ai_learning_events`, `ai_help_chunks`).

Not in MSSQL, by design:

- Generated document PDFs in `var/` (MSSQL keeps the key; the PDF can be regenerated).
- Database backups and logs in `var/` and `logs/`.
- Evolution API's own Postgres and Redis inside `evolution-api/` (third-party gateway state).
- Single-use WhatsApp button nonces in Redis, or memory when Redis is down (48-hour action window,
  72-hour replay guard). A lost nonce makes the button refuse, never accept, so nothing is at risk.

Do not add SQLite files, JSON data files or a second database for application data. Unit tests
use in-memory SQLite only.

## Naming Conventions

- Python modules: lowercase snake case; time-tracking modules start with `tt_`.
- Tables: plural `snake_case`; ORM classes end in `Row` (for example `EssRequestRow`).
- API paths: `/v1/<resource>` in kebab or plain lowercase; errors are `DomainError(code, message)`.
- New columns are additive and nullable, added through the existing ensure functions; nothing is
  dropped or altered without approval.
- Tests: `test_<feature>.py`; e2e specs: `<feature>.spec.ts`.
- Reports in `tests/reports/` are updated in place (no `_v2` copies).

## Where to Add New Code

| Change | Put it in | Test it in |
| --- | --- | --- |
| A business rule | `src/airfare_management/domain/` | `tests/unit/` |
| A use case or report | `src/airfare_management/application/` | `tests/unit/` or `tests/integration/` |
| An endpoint | a router in `src/airfare_management/api/routers/` (or `src/airfare_management/api/main.py` beside its feature) | `tests/unit/` with the TestClient |
| A table or column | `src/airfare_management/infrastructure/schema.py` plus an ensure function | `tests/unit/` |
| AI behaviour | `src/airfare_management/ai_agent/` | `tests/unit/` with `synthesize` stubbed |
| Help text | `docs/help/ATLAS_HCM_User_Guide.md` (headings become Help sections) | restart, or "Sync help library" |
| A screen | `C:\Airfare_Allowance\atlas-next\app\(app)\` then build and copy to `src/airfare_management/interface/web_dist_next/` | `tests/e2e/` with mocked writes |
| An operator script | `scripts/` (credentials from settings or environment only) | compiled by `tests/unit/test_structure_doc.py` |
