"""Admin erase/backups/audit — extracted from api.main."""

from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from airfare_management.api.dependencies import Claims
from airfare_management.config import Settings
from airfare_management.domain.models import DomainError
from airfare_management.infrastructure.backup import (
    browse_backup_folders,
    create_backup_subfolder,
    create_logical_backup,
    create_native_mssql_backup,
    import_uploaded_backup,
    list_backups,
    normalize_backup_root,
    persist_backup_root,
    prune_backups,
    resolve_backup_file,
    resolve_mssql_login,
    restore_logical_backup,
    restore_native_mssql,
    reveal_backup_folder,
)
from airfare_management.infrastructure.database import AuditRow
from airfare_management.infrastructure.schema import UserRow


def create_admin_router(
    database: Callable[[], Generator[Session, None, None]],
    authorized: Callable[..., Callable[[Claims], Claims]],
    config: Settings,
    preference_cache: Any,
) -> APIRouter:
    """Wire /v1/admin/* and /v1/audit."""
    import airfare_management.api.main as M

    EraseDataRequest = M.EraseDataRequest
    BackupCreateRequest = M.BackupCreateRequest
    BackupRestoreRequest = M.BackupRestoreRequest
    BackupRootRequest = M.BackupRootRequest
    BackupBrowseFolderRequest = M.BackupBrowseFolderRequest
    BackupRevealRequest = M.BackupRevealRequest
    _erase_operational_data = M._erase_operational_data
    _seed_default_preferences = M._seed_default_preferences

    router = APIRouter(tags=["admin"])

    @router.post("/v1/admin/erase-data")
    def erase_operational_data(
        payload: EraseDataRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        counts = _erase_operational_data(session)
        restored = _seed_default_preferences(session)
        preference_cache.clear()
        return {
            "status": "erased",
            "confirm": payload.confirm,
            "cleared": counts,
            "defaults_restored": restored,
            "erased_at": datetime.now(UTC),
        }

    @router.get("/v1/admin/backups")
    def admin_list_backups(
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        rows = list_backups(config.backup_root)
        native = str(config.database_url).startswith("mssql")
        credentials_ready = False
        credential_hint = ""
        if native:
            try:
                resolve_mssql_login(
                    config.database_url,
                    db_user=config.db_user,
                    db_password=config.db_password,
                    server=config.db_server,
                )
                credentials_ready = True
            except DomainError as error:
                credential_hint = str(error)
        return {
            "backup_root": str(Path(config.backup_root).resolve()),
            "retention_days": config.backup_retention_days,
            "native_mssql_available": native,
            "native_credentials_ready": credentials_ready,
            "native_credential_hint": credential_hint,
            "count": len(rows),
            "backups": [
                {
                    "file_name": item.file_name,
                    "kind": item.kind,
                    "size_bytes": item.size_bytes,
                    "created_at": item.created_at,
                    "sha256": item.sha256,
                }
                for item in rows
            ],
        }

    @router.get("/v1/admin/backups/browse")
    def admin_browse_backup_folders(
        _: Annotated[Claims, Depends(authorized("admin"))],
        path: Annotated[str, Query(max_length=500)] = "",
    ) -> dict[str, Any]:
        return browse_backup_folders(path or None, current_root=config.backup_root)

    @router.post("/v1/admin/backups/browse/mkdir")
    def admin_create_backup_folder(
        payload: BackupBrowseFolderRequest,
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        return create_backup_subfolder(payload.parent, payload.name)

    @router.post("/v1/admin/backups/browse/reveal")
    def admin_reveal_backup_folder(
        payload: BackupRevealRequest,
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        return reveal_backup_folder(payload.path)

    @router.put("/v1/admin/backups/root")
    def admin_set_backup_root(
        payload: BackupRootRequest,
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        path = normalize_backup_root(payload.path)
        resolved = persist_backup_root(path, config)
        rows = list_backups(resolved)
        return {
            "status": "updated",
            "backup_root": resolved,
            "count": len(rows),
        }

    @router.post("/v1/admin/backups", status_code=201)
    def admin_create_backup(
        payload: BackupCreateRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        if payload.kind == "mssql":
            created = create_native_mssql_backup(
                database_url=config.database_url,
                root=config.backup_root,
                db_user=config.db_user,
                db_password=config.db_password,
                server=config.db_server,
            )
        else:
            created = create_logical_backup(session, config.backup_root, label="HCM")
        pruned = prune_backups(config.backup_root, config.backup_retention_days)
        return {
            "status": "created",
            "file_name": created.file_name,
            "kind": created.kind,
            "size_bytes": created.size_bytes,
            "sha256": created.sha256,
            "created_at": created.created_at,
            "pruned": pruned,
            "backup_root": str(Path(config.backup_root).resolve()),
        }

    @router.post("/v1/admin/backups/upload", status_code=201)
    async def admin_upload_backup(
        _: Annotated[Claims, Depends(authorized("admin"))],
        file: Annotated[UploadFile, File()],
    ) -> dict[str, Any]:
        raw_name = (file.filename or "").strip() or "upload.bak"
        content = await file.read()
        created = import_uploaded_backup(config.backup_root, raw_name, content)
        return {
            "status": "uploaded",
            "file_name": created.file_name,
            "kind": created.kind,
            "size_bytes": created.size_bytes,
            "sha256": created.sha256,
            "created_at": created.created_at,
            "backup_root": str(Path(config.backup_root).resolve()),
        }

    @router.get("/v1/admin/backups/{file_name}/download")
    def admin_download_backup(
        file_name: str,
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> FileResponse:
        path = resolve_backup_file(config.backup_root, file_name)
        media = (
            "application/json"
            if path.suffix.lower() == ".json"
            else "application/octet-stream"
        )
        ascii_name = path.name.encode("ascii", "ignore").decode("ascii") or "backup"
        disposition = (
            f"attachment; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(path.name)}"
        )
        return FileResponse(
            path,
            media_type=media,
            filename=path.name,
            headers={"Content-Disposition": disposition},
        )

    @router.post("/v1/admin/backups/restore")
    def admin_restore_backup(
        payload: BackupRestoreRequest,
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> dict[str, Any]:
        path = resolve_backup_file(config.backup_root, payload.file_name)
        if path.suffix.lower() == ".bak":
            result = restore_native_mssql(
                database_url=config.database_url,
                backup_path=path,
                db_user=config.db_user,
                db_password=config.db_password,
                server=config.db_server,
            )
        else:
            result = restore_logical_backup(
                session,
                path,
                erase_fn=_erase_operational_data,
                seed_preferences_fn=_seed_default_preferences,
            )
            preference_cache.clear()
        return {**result, "confirm": payload.confirm, "restored_at": datetime.now(UTC)}

    @router.delete("/v1/admin/backups/{file_name}", status_code=204)
    def admin_delete_backup(
        file_name: str,
        _: Annotated[Claims, Depends(authorized("admin"))],
    ) -> Response:
        path = resolve_backup_file(config.backup_root, file_name)
        path.unlink(missing_ok=False)
        return Response(status_code=204)

    @router.get("/v1/audit")
    def list_audit_events(
        session: Annotated[Session, Depends(database)],
        _: Annotated[Claims, Depends(authorized("admin"))],
        entity_type: Annotated[str, Query(max_length=100)] = "",
        action: Annotated[str, Query(max_length=20)] = "",
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        query = select(AuditRow)
        if entity_type:
            query = query.where(AuditRow.entity_type == entity_type)
        if action:
            query = query.where(AuditRow.action == action)
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = session.scalars(
            # id is the clustered identity and follows insert time; occurred_at has no index.
            query.order_by(AuditRow.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        actors = {
            user.id: user.username
            for user in session.scalars(select(UserRow).where(UserRow.deleted_at.is_(None)))
        }
        return {
            "total": total,
            "events": [
                {
                    "id": row.id,
                    "occurred_at": row.occurred_at.isoformat() if row.occurred_at else None,
                    "actor": actors.get(row.actor_id or "", row.actor_id),
                    "correlation_id": row.correlation_id,
                    "ip_address": row.ip_address,
                    "action": row.action,
                    "entity_type": row.entity_type,
                    "entity_id": row.entity_id,
                    "changes": row.changes,
                }
                for row in rows
            ],
        }

    return router

