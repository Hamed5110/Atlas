"""HTTP client for Evolution API v2."""

from __future__ import annotations

import logging
from typing import Any

import httpx

LOGGER = logging.getLogger("airfare.whatsapp.evolution")

WEBHOOK_EVENTS = [
    "QRCODE_UPDATED",
    "CONNECTION_UPDATE",
    "MESSAGES_UPSERT",
    "MESSAGES_UPDATE",
    "SEND_MESSAGE",
]

# Production phone / instance that must never be wiped by heal, keepalive, or lab cleanup.
# Hard logout of these forces a new QR and drops live WhatsApp (97334130996).
PROTECTED_INSTANCE_NAMES = frozenset({"centrahub"})
PROTECTED_OWNER_PHONES = frozenset({"97334130996"})
LAB_INSTANCE_MARKERS = ("smoke", "atlas-test", "lab-test")


def _digits_only(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _instance_row_name(row: dict[str, Any]) -> str:
    return str(
        row.get("instanceName")
        or row.get("name")
        or (row.get("instance") or {}).get("instanceName")
        or (row.get("instance") or {}).get("name")
        or ""
    ).strip()


def _instance_row_phone(row: dict[str, Any]) -> str:
    phone = str(row.get("ownerJid") or row.get("owner") or row.get("number") or "")
    if "@" in phone:
        phone = phone.split("@", 1)[0]
    return _digits_only(phone)


def is_lab_instance_name(name: str) -> bool:
    n = (name or "").strip().casefold()
    if not n:
        return False
    return any(marker in n for marker in LAB_INSTANCE_MARKERS)


class EvolutionError(Exception):
    """Evolution API call failed."""

    def __init__(self, message: str, *, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


def _evolution_error_detail(data: Any) -> str:
    """Prefer nested response.message (Baileys) over generic HTTP error labels."""
    if not isinstance(data, dict):
        return str(data)[:180] if data else ""

    def _flatten(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, list):
            parts = [_flatten(v) for v in value]
            return "; ".join(p for p in parts if p)
        if isinstance(value, dict):
            return _flatten(
                value.get("message")
                or value.get("error")
                or value.get("response")
                or value.get("msg")
            )
        text = str(value).strip()
        if text.lower() in {"internal server error", "an internal server error occurred"}:
            return ""
        return text

    nested = data.get("response")
    detail = _flatten(nested) or _flatten(data.get("message")) or _flatten(data.get("error"))
    if not detail:
        detail = _flatten(data.get("raw")) or str(data)[:180]
    return detail[:220]


def is_connection_closed_error(exc: BaseException | str) -> bool:
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "connection closed",
            "not connected",
            "session closed",
            "logged out",
        )
    )


class EvolutionClient:
    """Thin Evolution v2 client. Browser never holds apikey — BFF only."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        # Large A4 PDFs as base64 need a longer Evolution round-trip.
        self.media_timeout = max(timeout, 120.0)

    def enabled(self) -> bool:
        return bool(self.base_url and self.api_key)

    def _headers(self) -> dict[str, str]:
        return {"apikey": self.api_key, "Content-Type": "application/json"}

    def _request(
        self,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=timeout if timeout is not None else self.timeout) as client:
                resp = client.request(method, url, headers=self._headers(), json=json_body)
        except httpx.HTTPError as exc:
            raise EvolutionError(f"Evolution unreachable: {exc}") from exc
        try:
            data = resp.json() if resp.content else {}
        except Exception:  # noqa: BLE001
            data = {"raw": resp.text[:500]}
        if resp.status_code >= 400:
            detail = _evolution_error_detail(data)
            suffix = f": {detail}" if detail else ""
            raise EvolutionError(
                f"Evolution {method} {path} failed ({resp.status_code}){suffix}",
                status_code=resp.status_code,
                payload=data,
            )
        return data

    def create_instance(
        self,
        *,
        instance_name: str,
        integration: str,
        qrcode: bool = True,
        webhook_url: str | None = None,
        webhook_secret: str | None = None,
        token: str | None = None,
        number: str | None = None,
        business_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "instanceName": instance_name,
            "integration": integration,
            "qrcode": bool(qrcode and "BAILEYS" in integration.upper()),
        }
        if token:
            body["token"] = token
        if number:
            body["number"] = number
        if business_id:
            body["businessId"] = business_id
        if webhook_url:
            # byEvents=True appends /{event} to the URL (e.g. .../messages-update).
            # ATLAS accepts both the base path and /{event} suffixes.
            body["webhook"] = {
                "enabled": True,
                "url": webhook_url.rstrip("/"),
                "byEvents": True,
                "base64": False,
                "events": WEBHOOK_EVENTS,
                "headers": {"Authorization": f"Bearer {webhook_secret or ''}"},
            }
        return self._request("POST", "/instance/create", body)

    def is_protected_session(self, instance_name: str) -> bool:
        """True when logout/delete would wipe the production linked phone."""
        name = (instance_name or "").strip()
        if not name:
            return False
        if name.casefold() in PROTECTED_INSTANCE_NAMES:
            return True
        try:
            from airfare_management.config import get_settings

            preferred = (get_settings().whatsapp_default_instance or "").strip()
            if preferred and name.casefold() == preferred.casefold():
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            rows = self.fetch_instances()
        except EvolutionError:
            return name.casefold() in PROTECTED_INSTANCE_NAMES
        if not isinstance(rows, list):
            return False
        for row in rows:
            if not isinstance(row, dict):
                continue
            if _instance_row_name(row).casefold() != name.casefold():
                continue
            phone = _instance_row_phone(row)
            if phone in PROTECTED_OWNER_PHONES:
                return True
        return False

    def delete_instance(self, instance_name: str, *, force: bool = False) -> dict[str, Any]:
        """Remove instance (Evolution #2403 / #2647 recovery for zombie sessions)."""
        if not force and self.is_protected_session(instance_name):
            raise EvolutionError(
                f"Refusing delete of protected WhatsApp session '{instance_name}' "
                f"(phone {','.join(sorted(PROTECTED_OWNER_PHONES))} must stay linked).",
                status_code=403,
            )
        try:
            return self._request("DELETE", f"/instance/delete/{instance_name}")
        except EvolutionError as exc:
            # Name may already be gone; treat as cleaned if fetch no longer lists it.
            try:
                rows = self.fetch_instances()
                names = []
                if isinstance(rows, list):
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        names.append(_instance_row_name(row))
                if instance_name not in names:
                    return {"status": "SUCCESS", "recovered_from": str(exc)[:120]}
            except EvolutionError:
                pass
            raise

    def logout(self, instance_name: str, *, force: bool = False) -> dict[str, Any]:
        """Close WhatsApp session (QR required to reconnect)."""
        if not force and self.is_protected_session(instance_name):
            raise EvolutionError(
                f"Refusing logout of protected WhatsApp session '{instance_name}' "
                f"(phone {','.join(sorted(PROTECTED_OWNER_PHONES))} must stay linked).",
                status_code=403,
            )
        try:
            return self._request("DELETE", f"/instance/logout/{instance_name}")
        except EvolutionError as exc:
            # Evolution may 500 after logout succeeded — treat closed as success.
            if self.live_state(instance_name) != "open":
                return {"status": "SUCCESS", "recovered_from": str(exc)[:120]}
            raise

    def extract_qr_base64(self, payload: Any) -> str | None:
        if not isinstance(payload, dict):
            return None
        qr = payload.get("base64")
        nested = payload.get("qrcode")
        if not qr and isinstance(nested, dict):
            qr = nested.get("base64")
        if not qr and isinstance(nested, str) and len(nested) > 40:
            qr = nested
        if isinstance(qr, str) and qr.strip():
            return qr.strip()
        return None

    def connect(self, instance_name: str) -> dict[str, Any]:
        return self._request("GET", f"/instance/connect/{instance_name}")

    def restart(self, instance_name: str) -> dict[str, Any]:
        """Refresh Baileys socket without destroying QR session (when supported)."""
        try:
            return self._request("PUT", f"/instance/restart/{instance_name}")
        except EvolutionError:
            # Some builds expose POST restart
            return self._request("POST", f"/instance/restart/{instance_name}")

    def find_settings(self, instance_name: str) -> dict[str, Any]:
        """GET /settings/find/{instance} — Evolution instance behaviour flags."""
        return self._request("GET", f"/settings/find/{instance_name}")

    def set_settings(
        self,
        instance_name: str,
        *,
        reject_call: bool = False,
        groups_ignore: bool = True,
        always_online: bool = True,
        read_messages: bool = False,
        read_status: bool = False,
        sync_full_history: bool = False,
        msg_call: str = "",
    ) -> dict[str, Any]:
        """POST /settings/set/{instance} — Baileys markOnlineOnConnect ← alwaysOnline.

        Research (EvolutionAPI baileys.service + settings API): alwaysOnline maps to
        markOnlineOnConnect so presence stays available; without it idle sessions look
        offline even while the socket is open. Soft reconnect still needed for 408 closes.
        """
        body = {
            "rejectCall": bool(reject_call),
            "msgCall": msg_call or "",
            "groupsIgnore": bool(groups_ignore),
            "alwaysOnline": bool(always_online),
            "readMessages": bool(read_messages),
            "readStatus": bool(read_status),
            "syncFullHistory": bool(sync_full_history),
        }
        return self._request("POST", f"/settings/set/{instance_name}", body)

    def ensure_always_online(self, instance_name: str) -> dict[str, Any]:
        """Idempotent: set alwaysOnline=true without wiping other flags when readable."""
        reject_call = False
        groups_ignore = True
        read_messages = False
        read_status = False
        sync_full_history = False
        msg_call = ""
        try:
            found = self.find_settings(instance_name)
            raw = found.get("settings") if isinstance(found, dict) else None
            if isinstance(raw, dict):
                # Response may nest again under settings.settings
                nested = raw.get("settings") if isinstance(raw.get("settings"), dict) else raw
                def _flag(*keys: str, default: bool = False) -> bool:
                    for key in keys:
                        if key in nested:
                            return bool(nested.get(key))
                    return default

                reject_call = _flag("rejectCall", "reject_call", default=False)
                groups_ignore = _flag("groupsIgnore", "groups_ignore", default=True)
                read_messages = _flag("readMessages", "read_messages", default=False)
                read_status = _flag("readStatus", "read_status", default=False)
                sync_full_history = _flag("syncFullHistory", "sync_full_history", default=False)
                msg_call = str(nested.get("msgCall") or nested.get("msg_call") or "")
                if _flag("alwaysOnline", "always_online", default=False):
                    return {"ok": True, "already": True, "alwaysOnline": True}
        except EvolutionError:
            pass
        try:
            self.set_settings(
                instance_name,
                reject_call=reject_call,
                groups_ignore=groups_ignore,
                always_online=True,
                read_messages=read_messages,
                read_status=read_status,
                sync_full_history=sync_full_history,
                msg_call=msg_call,
            )
            return {"ok": True, "already": False, "alwaysOnline": True}
        except EvolutionError as exc:
            return {"ok": False, "error": str(exc)[:200]}

    def soft_reconnect(self, instance_name: str) -> dict[str, Any]:
        """Idle keepalive: connect when close; never logout/delete (session survives).

        Evolution Baileys keepAliveIntervalMs=30s; transient 408/428 closes are normal
        (EvolutionAPI#2732). Calling logout/delete on idle would force a new QR scan.
        """
        state = self.live_state(instance_name)
        out: dict[str, Any] = {"instance": instance_name, "before": state}
        if state == "open":
            out["action"] = "none"
            out["after"] = "open"
            return out
        if state == "connecting":
            out["action"] = "wait"
            out["after"] = state
            return out
        try:
            self.connect(instance_name)
            out["action"] = "connect"
        except EvolutionError as exc:
            out["action"] = "connect_failed"
            out["error"] = str(exc)[:160]
            out["after"] = self.live_state(instance_name)
            return out
        # Poll only — do not call wait_until_open (would connect again / storm sockets).
        import time

        after = "unknown"
        for _ in range(4):
            time.sleep(1.0)
            after = self.live_state(instance_name)
            if after == "open":
                after = self.require_stable_open(instance_name, settle_seconds=0.4)
                break
        out["after"] = after
        return out

    def connection_state(self, instance_name: str) -> dict[str, Any]:
        return self._request("GET", f"/instance/connectionState/{instance_name}")

    def live_state(self, instance_name: str) -> str:
        """Authoritative connection state string (open/close/connecting/…)."""
        try:
            live = self.connection_state(instance_name)
        except EvolutionError:
            return "unknown"
        if not isinstance(live, dict):
            return "unknown"
        inst = live.get("instance") if isinstance(live.get("instance"), dict) else live
        return str((inst or {}).get("state") or "unknown").lower()

    def require_stable_open(
        self,
        instance_name: str,
        *,
        settle_seconds: float = 0.6,
    ) -> str:
        """Dual-confirm Baileys is open (list/open flaps are common — EvolutionAPI#1286).

        Returns ``open`` only if two consecutive live reads agree. Otherwise returns
        the latest non-open state so callers can refuse before sendText/sendMedia.
        """
        import time

        first = self.live_state(instance_name)
        if first != "open":
            return first
        time.sleep(max(0.2, settle_seconds))
        second = self.live_state(instance_name)
        return second if second == "open" else second

    def wait_until_open(
        self,
        instance_name: str,
        *,
        attempts: int = 8,
        sleep_seconds: float = 1.25,
    ) -> str:
        """Poll live state until open; connect at most once to avoid Baileys storms."""
        import time

        state = self.live_state(instance_name)
        if state == "open":
            return self.require_stable_open(instance_name, settle_seconds=0.5)
        # One reconnect attempt only — repeated connect/restart floods createClient
        # (Evolution #2656 concurrent sockets → Connection Closed).
        try:
            if state in ("close", "closed", "unknown", "refused"):
                try:
                    self.connect(instance_name)
                except EvolutionError:
                    pass
            elif state == "connecting":
                pass
            else:
                try:
                    self.connect(instance_name)
                except EvolutionError:
                    pass
        except EvolutionError:
            pass
        for _ in range(max(1, attempts)):
            time.sleep(max(0.2, sleep_seconds))
            state = self.live_state(instance_name)
            if state == "open":
                return self.require_stable_open(instance_name, settle_seconds=0.5)
        return state

    def _refuse_not_open(self, op: str, instance_name: str, state: str) -> None:
        raise EvolutionError(
            f"Evolution {op} refused: instance '{instance_name}' state={state} "
            "(scan QR until Connected). Refs: EvolutionAPI#1286 Connection Closed, #2498 stream 515.",
            status_code=503,
            payload={"state": state, "instance": instance_name, "op": op},
        )

    def send_media_resilient(
        self,
        instance_name: str,
        *,
        number: str,
        mediatype: str,
        mimetype: str,
        media: str,
        file_name: str,
        caption: str = "",
        retries: int = 2,
    ) -> dict[str, Any]:
        """sendMedia with reconnect+retry; refuse when Baileys is not open (avoids opaque 500)."""
        last: EvolutionError | None = None
        for attempt in range(retries + 1):
            state = self.require_stable_open(instance_name)
            if state != "open":
                self.wait_until_open(instance_name, attempts=4, sleep_seconds=1.0)
                state = self.require_stable_open(instance_name)
            if state != "open":
                self._refuse_not_open("sendMedia", instance_name, state)
            try:
                return self.send_media(
                    instance_name,
                    number=number,
                    mediatype=mediatype,
                    mimetype=mimetype,
                    media=media,
                    file_name=file_name,
                    caption=caption,
                )
            except EvolutionError as exc:
                last = exc
                if attempt >= retries or not is_connection_closed_error(exc):
                    raise
                LOGGER.warning(
                    "Evolution sendMedia connection closed; reconnecting (%s/%s)",
                    attempt + 1,
                    retries,
                )
                try:
                    self.connect(instance_name)
                except EvolutionError:
                    pass
        assert last is not None
        raise last

    def send_text_resilient(
        self,
        instance_name: str,
        number: str,
        text: str,
        *,
        retries: int = 2,
    ) -> dict[str, Any]:
        """sendText with reconnect+retry; refuse when not open (same gate as sendMedia).

        Prior bug: waited then still POSTed while connecting/close → Evolution 500
        "Internal Server Error" / Connection Closed (EvolutionAPI#1286, #1412).
        """
        last: EvolutionError | None = None
        for attempt in range(retries + 1):
            state = self.require_stable_open(instance_name)
            if state != "open":
                self.wait_until_open(instance_name, attempts=4, sleep_seconds=1.0)
                state = self.require_stable_open(instance_name)
            if state != "open":
                self._refuse_not_open("sendText", instance_name, state)
            try:
                return self.send_text(instance_name, number, text)
            except EvolutionError as exc:
                last = exc
                if attempt >= retries or not is_connection_closed_error(exc):
                    # Bare 500 with empty detail while socket is dead — surface as closed.
                    if (
                        exc.status_code == 500
                        and self.live_state(instance_name) != "open"
                        and "refused" not in str(exc).lower()
                    ):
                        raise EvolutionError(
                            f"{exc}. Session not Connected (live={self.live_state(instance_name)}); "
                            "scan QR until Connected before retry.",
                            status_code=503,
                            payload=exc.payload,
                        ) from exc
                    raise
                LOGGER.warning(
                    "Evolution sendText connection closed; reconnecting (%s/%s)",
                    attempt + 1,
                    retries,
                )
                try:
                    self.connect(instance_name)
                except EvolutionError:
                    pass
        assert last is not None
        raise last

    def resolve_open_instance(self, preferred: str | None = None) -> tuple[str | None, str]:
        """Return (instance_name, state) for an open session; prefer ``preferred`` if open."""
        preferred = (preferred or "").strip()
        rows = self.fetch_instances()
        if not isinstance(rows, list):
            rows = []
        candidates: list[tuple[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(
                row.get("instanceName")
                or row.get("name")
                or (row.get("instance") or {}).get("instanceName")
                or ""
            ).strip()
            if not name:
                continue
            state = str(
                row.get("connectionStatus")
                or row.get("status")
                or (row.get("instance") or {}).get("status")
                or ""
            ).lower()
            # Live connectionState is authoritative when list status is stale
            try:
                live = self.connection_state(name)
                if isinstance(live, dict):
                    inst = live.get("instance") if isinstance(live.get("instance"), dict) else live
                    state = str((inst or {}).get("state") or state).lower()
            except EvolutionError:
                pass
            candidates.append((name, state))
        if preferred:
            for name, state in candidates:
                if name == preferred and state == "open":
                    return name, state
        for name, state in candidates:
            if state == "open":
                return name, state
        if preferred:
            for name, state in candidates:
                if name == preferred:
                    return name, state or "unknown"
        return (candidates[0] if candidates else (None, "none"))[0], (
            candidates[0][1] if candidates else "none"
        )

    def fetch_instances(self) -> Any:
        return self._request("GET", "/instance/fetchInstances")

    def set_webhook(self, instance_name: str, webhook_url: str, webhook_secret: str) -> dict[str, Any]:
        # Evolution v2 expects nested webhook + byEvents (not legacy webhookByEvents alone).
        nested = {
            "enabled": True,
            "url": webhook_url.rstrip("/"),
            "byEvents": True,
            "base64": False,
            "events": WEBHOOK_EVENTS,
            "headers": {"Authorization": f"Bearer {webhook_secret}"},
        }
        try:
            return self._request("POST", f"/webhook/set/{instance_name}", {"webhook": nested})
        except EvolutionError:
            # Older shapes: flat body with webhookByEvents alias
            flat = {
                "enabled": True,
                "url": nested["url"],
                "webhookByEvents": True,
                "webhookBase64": False,
                "events": WEBHOOK_EVENTS,
                "headers": nested["headers"],
            }
            return self._request("POST", f"/webhook/set/{instance_name}", flat)

    def send_text(self, instance_name: str, number: str, text: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/message/sendText/{instance_name}",
            {"number": number, "text": text},
        )

    @staticmethod
    def _normalize_media_base64(media: str, mimetype: str = "application/pdf") -> str:
        """Return raw base64 for Evolution sendMedia.

        Evolution's controller uses class-validator ``isBase64`` / ``isURL``.
        A ``data:…;base64,…`` URI fails both checks → HTTP 400
        ``Owned media must be a url or base64``. Baileys then does
        ``Buffer.from(media, 'base64')``, so raw base64 is required.
        """
        _ = mimetype  # retained for call-site clarity / future mime checks
        raw = (media or "").strip()
        if not raw:
            return raw
        if raw.startswith(("http://", "https://")):
            return raw
        if raw.startswith("data:") and "," in raw:
            raw = raw.split(",", 1)[1]
        # class-validator isBase64 rejects whitespace/newlines
        return "".join(raw.split())

    # Back-compat alias (older call sites / docs); now strips data-URI → raw base64.
    _as_data_uri = _normalize_media_base64

    def send_media(
        self,
        instance_name: str,
        *,
        number: str,
        mediatype: str,
        mimetype: str,
        media: str,
        file_name: str,
        caption: str = "",
    ) -> dict[str, Any]:
        # fileName is mandatory for base64 documents (Evolution BadRequest otherwise).
        safe_name = (file_name or "document.pdf").strip() or "document.pdf"
        if mediatype == "document" and "." not in safe_name:
            safe_name = f"{safe_name}.pdf"
        return self._request(
            "POST",
            f"/message/sendMedia/{instance_name}",
            {
                "number": number,
                "mediatype": mediatype,
                "mimetype": mimetype,
                "media": self._normalize_media_base64(media, mimetype),
                # fileName required for documents; filename alias for older Evolution builds
                # (https://github.com/EvolutionAPI/evolution-api/issues/2459)
                "fileName": safe_name,
                "filename": safe_name,
                "caption": caption or "",
            },
            timeout=self.media_timeout,
        )

    def send_template(self, instance_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/message/sendTemplate/{instance_name}", payload)
