"""WhatsApp via Docker Compose (Evolution + Postgres + Redis). Docker Desktop required; host Node optional."""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from airfare_management.setup.config_writer import read_env, write_env
from airfare_management.setup.events import SetupError


COMPOSE_PROJECT = "atlas-evolution"


def _docker_exe() -> Path:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "resources" / "bin" / "docker.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "resources" / "docker.exe",
        Path(shutil.which("docker") or ""),
    ]
    for path in candidates:
        if path and path.is_file():
            return path
    raise SetupError("E430", "docker.exe not found. Install Docker Desktop, sign in if prompted, then Repair.")


def _run(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 600,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed docker/compose argv
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def wait_for_docker(report: Callable[[str], None], *, attempts: int = 60) -> Path:
    docker = _docker_exe()
    for i in range(1, attempts + 1):
        result = _run([str(docker), "info"], timeout=30)
        if result.returncode == 0:
            report("Docker engine is ready")
            return docker
        if i == 1:
            desktop = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe"
            if desktop.is_file():
                report("Starting Docker Desktop...")
                subprocess.Popen(  # noqa: S603
                    [str(desktop)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        time.sleep(5)
    raise SetupError(
        "E431",
        "Docker Desktop installed but the engine did not become ready. "
        "Open Docker Desktop once, complete WSL setup if asked, reboot if required, then Repair.",
    )


def write_compose_env(
    compose_dir: Path,
    *,
    api_key: str,
    pg_password: str,
    host_port: int,
) -> Path:
    template = compose_dir / "env.template"
    if not template.is_file():
        raise SetupError("E432", f"env.template missing under {compose_dir}")
    text = template.read_text(encoding="utf-8")
    text = text.replace("__ATLAS_EVOLUTION_API_KEY__", api_key)
    text = text.replace("__ATLAS_PG_PASSWORD__", pg_password)
    text = text.replace("__ATLAS_HOST_PORT__", str(host_port))
    text = text.replace("SERVER_URL=http://127.0.0.1:8080", f"SERVER_URL=http://127.0.0.1:{host_port}")
    env_path = compose_dir / ".env"
    env_path.write_text(text, encoding="utf-8")
    return env_path


def compose_up(docker: Path, compose_dir: Path, report: Callable[[str], None]) -> None:
    compose_file = compose_dir / "docker-compose.yml"
    if not compose_file.is_file():
        raise SetupError("E432", f"docker-compose.yml missing under {compose_dir}")
    env = dict(os.environ)
    # Load host port into process env for compose interpolation.
    for line in (compose_dir / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("EVOLUTION_HOST_PORT="):
            env["EVOLUTION_HOST_PORT"] = line.split("=", 1)[1].strip()
        if line.startswith("POSTGRES_PASSWORD="):
            env["POSTGRES_PASSWORD"] = line.split("=", 1)[1].strip()
        if line.startswith("POSTGRES_DATABASE="):
            env["POSTGRES_DATABASE"] = line.split("=", 1)[1].strip()
        if line.startswith("POSTGRES_USERNAME="):
            env["POSTGRES_USERNAME"] = line.split("=", 1)[1].strip()

    report("Pulling Evolution / Postgres / Redis images (first run can take several minutes)...")
    pull = _run(
        [str(docker), "compose", "-p", COMPOSE_PROJECT, "-f", str(compose_file), "pull"],
        cwd=compose_dir,
        env=env,
        timeout=1800,
    )
    if pull.returncode != 0:
        report(f"compose pull warn: {(pull.stderr or pull.stdout)[-400:]}")

    report("Starting Evolution stack (docker compose up -d)...")
    up = _run(
        [str(docker), "compose", "-p", COMPOSE_PROJECT, "-f", str(compose_file), "up", "-d", "--remove-orphans"],
        cwd=compose_dir,
        env=env,
        timeout=600,
    )
    if up.returncode != 0:
        detail = (up.stderr or up.stdout or "").strip()[-800:]
        raise SetupError("E433", f"docker compose up failed: {detail}")


def wait_for_evolution(host_port: int, report: Callable[[str], None], *, attempts: int = 60) -> None:
    import httpx

    url = f"http://127.0.0.1:{host_port}/"
    for i in range(1, attempts + 1):
        try:
            resp = httpx.get(url, timeout=2.0)
            if resp.status_code < 500 and "evolution" in (resp.text or "").casefold():
                report(f"Evolution answering at {url}")
                return
        except httpx.HTTPError:
            pass
        time.sleep(3)
    raise SetupError("E410", f"Evolution Docker stack started but did not answer at {url}")


def provision_docker(
    *,
    compose_dir: Path,
    env_file: Path,
    host_port: int,
    report: Callable[[str], None],
) -> None:
    """Configure ATLAS .env for Docker Evolution and bring the compose stack up."""
    compose_dir = compose_dir.resolve()
    compose_dir.mkdir(parents=True, exist_ok=True)
    app_env = read_env(env_file)
    api_key = app_env.get("AIRFARE_EVOLUTION_API_KEY") or secrets.token_hex(24)
    pg_password = secrets.token_urlsafe(18)

    write_compose_env(compose_dir, api_key=api_key, pg_password=pg_password, host_port=host_port)
    values = dict(app_env)
    values["AIRFARE_EVOLUTION_ENABLED"] = "true"
    values["AIRFARE_EVOLUTION_BASE_URL"] = f"http://127.0.0.1:{host_port}"
    values["AIRFARE_EVOLUTION_API_KEY"] = api_key
    values["AIRFARE_WHATSAPP_RUNTIME"] = "docker"
    write_env(env_file, values)

    docker = wait_for_docker(report)
    compose_up(docker, compose_dir, report)
    wait_for_evolution(host_port, report)
    report(
        f"WhatsApp Docker stack ready (project {COMPOSE_PROJECT}, port {host_port}). "
        "Docker Desktop is required on this machine; host Node/PostgreSQL are not."
    )
