"""Command-line interface used by the installer. Exit code = numeric error code (0 = success)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from airfare_management.setup.events import EventLog, SetupError


def _load_env(env_path: Path) -> dict[str, str]:
    """Make the service settings visible to Settings(), Alembic env.py and the app import."""
    from airfare_management.setup.config_writer import read_env

    values = read_env(env_path)
    if not values.get("AIRFARE_DATABASE_URL"):
        raise SetupError("E205", f"{env_path} is missing or has no AIRFARE_DATABASE_URL")
    os.environ.update(values)
    os.chdir(env_path.parent)
    return values


def cmd_write_config(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.config_writer import write_config

    answers = Path(args.answers)
    base = Path(args.base_answers) if args.base_answers else None
    try:
        values = write_config(answers, Path(args.env), base_answers_path=base)
    finally:
        if args.delete_answers:
            answers.unlink(missing_ok=True)
            if base:
                base.unlink(missing_ok=True)
    log.info(f"Settings written to {args.env} (port {values.get('AIRFARE_PORT')})")


def cmd_provision(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.provision import provision

    values = _load_env(Path(args.env))
    app_root = Path(__file__).resolve().parents[3]
    result = provision(values["AIRFARE_DATABASE_URL"], app_root, args.recovery, log.info)
    log.info(f"Database ready: {result['database']} ({'created' if result['created'] else result['state']})")


def cmd_backup(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.provision import backup_database

    values = _load_env(Path(args.env))
    path = backup_database(values["AIRFARE_DATABASE_URL"], args.label, log.info)
    if path and args.record:
        Path(args.record).write_text(path, encoding="utf-8")


def cmd_grant_login(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.provision import grant_service_login

    values = _load_env(Path(args.env))
    grant_service_login(values["AIRFARE_DATABASE_URL"], args.login, log.info)


def cmd_retire_bootstrap(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.config_writer import retire_bootstrap_password

    retire_bootstrap_password(Path(args.env))
    log.info("Bootstrap administrator password removed from settings")


def cmd_check_sql(args: argparse.Namespace, log: EventLog) -> None:
    from sqlalchemy.engine import make_url

    from airfare_management.setup.provision import server_facts

    values = _load_env(Path(args.env))
    facts = server_facts(make_url(values["AIRFARE_DATABASE_URL"]))
    log.info(f"ODBC connection OK: SQL Server {facts['version']} as {facts['login']}", data=facts)


def cmd_health(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.health import api_health

    result = api_health(args.port, args.timeout)
    if not result.get("live"):
        raise SetupError("E403", f"API did not answer /health/live on port {args.port} within {args.timeout}s")
    if not result.get("ready"):
        raise SetupError("E403", f"API is up but /health reports a problem: {result.get('detail')}")
    log.info(f"API healthy on port {args.port}", data=result)


def cmd_ai_models(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.ai import ensure_models

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    pulled = ensure_models(args.base_url, models, log.info)
    log.info(f"AI models ready ({len(pulled)} downloaded)")


def cmd_whatsapp(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.config_writer import read_env, write_env
    from airfare_management.setup.evolution import provision

    answers_path = Path(args.answers)
    try:
        answers = json.loads(answers_path.read_text(encoding="utf-8-sig"))
    finally:
        if args.delete_answers:
            answers_path.unlink(missing_ok=True)
    env_path = Path(args.env)
    app_env = read_env(env_path)
    api_key = app_env.get("AIRFARE_EVOLUTION_API_KEY")
    if not api_key:
        raise SetupError("E205", "AIRFARE_EVOLUTION_API_KEY missing; write the service settings first")
    whatsapp = answers.get("whatsapp") or {}
    port = int(whatsapp.get("port") or 8080)
    provision(
        evo_dir=Path(args.evo_dir),
        node=Path(args.node),
        pg_bin=Path(whatsapp.get("pg_bin") or args.pg_bin),
        pg_port=int(whatsapp.get("pg_port") or 5432),
        superpassword=str(whatsapp.get("pg_superpassword") or ""),
        port=port,
        api_key=api_key,
        log_dir=log.log_dir,
        report=log.info,
    )
    # Keep ATLAS .env aligned with native Evolution (no Docker Desktop required).
    app_env["AIRFARE_EVOLUTION_ENABLED"] = "true"
    app_env["AIRFARE_EVOLUTION_BASE_URL"] = f"http://127.0.0.1:{port}"
    app_env["AIRFARE_WHATSAPP_RUNTIME"] = "native"
    write_env(env_path, app_env)
    log.info(f"ATLAS WhatsApp runtime=native at http://127.0.0.1:{port}")


def cmd_whatsapp_docker(args: argparse.Namespace, log: EventLog) -> None:
    """Install path for machines without native Node Evolution — Docker Desktop + Compose."""
    from airfare_management.setup.evolution_docker import provision_docker

    host_port = int(args.port)
    provision_docker(
        compose_dir=Path(args.compose_dir),
        env_file=Path(args.env),
        host_port=host_port,
        report=log.info,
    )


def cmd_diagnose(args: argparse.Namespace, log: EventLog) -> None:
    from airfare_management.setup.repair import diagnose, write_plan

    components = {name: name in args.components.split(",") for name in ("whatsapp", "ai")}
    findings = diagnose(
        install_dir=Path(args.install_dir),
        data_dir=Path(args.data_dir),
        components=components,
        current_run=log.run_id,
    )
    plan = write_plan(findings, Path(args.out))
    for finding in findings:
        log.write(
            "INFO" if finding.ok else "WARN",
            f"{finding.check}: {'OK' if finding.ok else 'PROBLEM'} - {finding.detail}",
            code=finding.code,
        )
    log.info(f"Repair plan: {len(plan)} action(s) -> {Path(args.out) / 'repair-plan.txt'}")


def service_environment(env_path: Path) -> dict[str, str]:
    """Settings for the API process: only the installer's .env, never ambient AIRFARE_* values."""
    from airfare_management.setup.config_writer import read_env

    values = read_env(env_path)
    if not values.get("AIRFARE_DATABASE_URL"):
        raise SetupError("E205", f"{env_path} is missing or has no AIRFARE_DATABASE_URL")
    for key in [k for k in os.environ if k.upper().startswith("AIRFARE_")]:
        del os.environ[key]
    os.environ.update(values)
    return values


def cmd_serve(args: argparse.Namespace, log: EventLog) -> None:
    import uvicorn

    values = service_environment(Path(args.env))
    os.chdir(Path(__file__).resolve().parents[3])
    host = values.get("AIRFARE_HOST") or "0.0.0.0"
    port = int(values.get("AIRFARE_PORT") or 3389)
    log.info(f"Starting ATLAS API on {host}:{port}")
    uvicorn.run("airfare_management.api.main:app", host=host, port=port, proxy_headers=True, log_level="info")


def cmd_schema_report(args: argparse.Namespace, log: EventLog) -> None:
    from sqlalchemy import create_engine, text

    values = _load_env(Path(args.env))
    engine = create_engine(values["AIRFARE_DATABASE_URL"])
    report: dict[str, Any] = {}
    try:
        with engine.connect() as conn:
            report["columns"] = sorted(
                f"{r[0]}.{r[1]}.{r[2]}:{r[3]}:{'null' if r[4] else 'notnull'}"
                for r in conn.execute(
                    text(
                        "SELECT s.name, t.name, c.name, ty.name, c.is_nullable FROM sys.columns c "
                        "JOIN sys.tables t ON t.object_id = c.object_id "
                        "JOIN sys.schemas s ON s.schema_id = t.schema_id "
                        "JOIN sys.types ty ON ty.user_type_id = c.user_type_id WHERE t.is_ms_shipped = 0"
                    )
                )
            )
            report["objects"] = sorted(
                f"{r[0]}.{r[1]}:{r[2].strip()}"
                for r in conn.execute(
                    text(
                        "SELECT s.name, o.name, o.type FROM sys.objects o "
                        "JOIN sys.schemas s ON s.schema_id = o.schema_id "
                        "WHERE o.is_ms_shipped = 0 AND o.type IN ('U','V','P','FN','IF','TF')"
                    )
                )
            )
            report["indexes"] = sorted(
                f"{r[0]}.{r[1]}"
                for r in conn.execute(
                    text(
                        "SELECT t.name, i.name FROM sys.indexes i JOIN sys.tables t ON t.object_id = i.object_id "
                        "WHERE i.name IS NOT NULL AND t.is_ms_shipped = 0"
                    )
                )
            )
    finally:
        engine.dispose()
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    log.info(f"Schema report written to {args.out}")


COMMANDS: dict[str, Callable[[argparse.Namespace, EventLog], None]] = {
    "write-config": cmd_write_config,
    "provision": cmd_provision,
    "backup": cmd_backup,
    "grant-login": cmd_grant_login,
    "retire-bootstrap": cmd_retire_bootstrap,
    "check-sql": cmd_check_sql,
    "health": cmd_health,
    "ai-models": cmd_ai_models,
    "whatsapp": cmd_whatsapp,
    "whatsapp-docker": cmd_whatsapp_docker,
    "diagnose": cmd_diagnose,
    "schema-report": cmd_schema_report,
    "serve": cmd_serve,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m airfare_management.setup")
    parser.add_argument("--log-dir", required=True)
    parser.add_argument("--run-id", default="manual")
    parser.add_argument("--version", default="")
    parser.add_argument("--mode", default="")
    parser.add_argument("--step", default="-")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("write-config")
    p.add_argument("--answers", required=True)
    p.add_argument("--env", required=True)
    p.add_argument("--base-answers", default="")
    p.add_argument("--delete-answers", action="store_true")

    p = sub.add_parser("provision")
    p.add_argument("--env", required=True)
    p.add_argument("--recovery", default="SIMPLE")

    p = sub.add_parser("backup")
    p.add_argument("--env", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--record", default="")

    p = sub.add_parser("grant-login")
    p.add_argument("--env", required=True)
    p.add_argument("--login", required=True)

    p = sub.add_parser("retire-bootstrap")
    p.add_argument("--env", required=True)

    p = sub.add_parser("check-sql")
    p.add_argument("--env", required=True)

    p = sub.add_parser("health")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--timeout", type=float, default=90)

    p = sub.add_parser("ai-models")
    p.add_argument("--base-url", default="http://127.0.0.1:11434")
    p.add_argument("--models", required=True)

    p = sub.add_parser("whatsapp")
    p.add_argument("--answers", required=True)
    p.add_argument("--env", required=True)
    p.add_argument("--evo-dir", required=True)
    p.add_argument("--node", required=True)
    p.add_argument("--pg-bin", default=r"C:\Program Files\PostgreSQL\17\bin")
    p.add_argument("--delete-answers", action="store_true")

    p = sub.add_parser("whatsapp-docker")
    p.add_argument("--env", required=True)
    p.add_argument("--compose-dir", required=True)
    p.add_argument("--port", type=int, default=8080)

    p = sub.add_parser("diagnose")
    p.add_argument("--install-dir", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--components", default="")
    p.add_argument("--out", required=True)

    p = sub.add_parser("schema-report")
    p.add_argument("--env", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("serve")
    p.add_argument("--env", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = EventLog(Path(args.log_dir), run_id=args.run_id, version=args.version, mode=args.mode, step=args.step)
    log.info(f"{args.command} started")
    try:
        COMMANDS[args.command](args, log)
    except SetupError as exc:
        log.error(str(exc), code=exc.code, exit_code=exc.exit_code, sublog=exc.sublog, exc=exc)
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - unexpected failures still get a full traceback
        log.error(f"Unexpected failure in {args.command}: {exc}", code="E599", exit_code=599, exc=exc)
        return 599
    log.info(f"{args.command} finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())
