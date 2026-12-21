"""Small, normalized async client for the CRIP platform."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from dataclasses import dataclass
from typing import Any

import httpx

from .domain import AlarmRecord
from .sm2 import sm2_encrypt_b64

USER_AGENT = "alarm-review/0.2"


class CripError(RuntimeError):
    """An expected CRIP connection or response error."""


@dataclass(frozen=True)
class OptionItem:
    id: str
    name: str


def stable_alarm_id(row: dict[str, Any]) -> str:
    """Return the platform identifier used by storage and status writes."""
    for key in ("data_id", "id", "alert_id"):
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    raise CripError("ALARM_ID_MISSING")


def normalize_alarm(row: dict[str, Any]) -> AlarmRecord:
    return AlarmRecord.from_crip(row)


def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("data", "result", "records", "items", "list", "rows"):
        value = payload.get(key)
        found = _records(value)
        if found:
            return found
    return []


def _options(rows: list[dict[str, Any]], name_keys: tuple[str, ...], id_keys: tuple[str, ...]) -> list[OptionItem]:
    result: list[OptionItem] = []
    seen: set[str] = set()
    for row in rows:
        name = next((row.get(key) for key in name_keys if row.get(key)), row.get("name"))
        ident = next((row.get(key) for key in id_keys if row.get(key)), name)
        if ident in (None, ""):
            continue
        item = OptionItem(str(ident), str(name or ident))
        if item.id not in seen:
            seen.add(item.id)
            result.append(item)
    return result


class CripAdapter:
    def __init__(self, config: Any, client: httpx.AsyncClient):
        self.config = config
        self.client = client
        self.token: str | None = None
        self._login_lock = asyncio.Lock()

    async def login(self) -> str:
        if not getattr(self.config, "password", ""):
            raise CripError("CRIP_CONFIG_REQUIRED")
        fingerprint_key = getattr(self.config, "fingerprint_key", "")
        fingerprint = hmac.new(
            str(fingerprint_key).encode(), USER_AGENT.encode(), hashlib.sha256
        ).hexdigest()
        key_response = await self.client.get(
            self._url("/um/get_public_key"),
            headers={"User-Agent": USER_AGENT, "X-Fingerprint": fingerprint},
        )
        if not key_response.is_success:
            raise CripError(f"CRIP_PUBLIC_KEY_HTTP_{key_response.status_code}")
        try:
            public_key = key_response.json()["public_key"]
            encrypted = sm2_encrypt_b64(public_key, self.config.password)
        except (KeyError, TypeError, ValueError):
            raise CripError("CRIP_PUBLIC_KEY_INVALID") from None
        response = await self.client.post(
            self._url("/um/user/login"),
            headers={"User-Agent": USER_AGENT},
            json={"username": self.config.username, "password": encrypted},
        )
        if not response.is_success:
            raise CripError(f"CRIP_LOGIN_HTTP_{response.status_code}")
        token = response.json().get("user_token")
        if not isinstance(token, str) or not token:
            raise CripError("CRIP_LOGIN_REJECTED")
        self.token = token
        return token

    async def _session(self, rejected: str | None = None) -> str:
        async with self._login_lock:
            if self.token is None or self.token == rejected:
                return await self.login()
            return self.token

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        token = await self._session()
        for attempt in range(2):
            response = await self.client.request(
                method,
                self._url(path),
                headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
                **kwargs,
            )
            if response.status_code != 401 or attempt:
                break
            token = await self._session(token)
        if not response.is_success:
            raise CripError(f"CRIP_REQUEST_HTTP_{response.status_code}")
        return response

    async def search(self, query: dict[str, Any]) -> tuple[list[AlarmRecord], int]:
        body = {key: value for key, value in query.items() if value not in (None, "")}
        body.setdefault("current", 1)
        body.setdefault("page_size", 50)
        response = await self.request("POST", "/cb/log/search", json=body)
        payload = response.json()
        rows = [normalize_alarm(row) for row in _records(payload)]
        total = int(payload.get("total", len(rows))) if isinstance(payload, dict) else len(rows)
        return rows, total

    async def cameras(self) -> list[OptionItem]:
        return await self._options("/usm/camera/list", ("camera_name", "name"), ("camera_uuid", "camera_id", "uuid", "id"))

    async def algorithms(self) -> list[OptionItem]:
        response = await self.request("GET", "/am/algorithm/installed/list", params={"current": 1, "page_size": 200})
        rows = _records(response.json())
        if not rows:
            response = await self.request("GET", "/am/algorithm/library/list", params={"current": 1, "page_size": 200})
            rows = _records(response.json())
        return _options(rows, ("algorithm_name", "name"), ("algorithm_id", "uuid", "id"))

    async def tasks(self) -> list[OptionItem]:
        return await self._options("/vam/stream/jobs", ("job_name", "name"), ("id", "job_id", "uuid"))

    async def _options(self, path: str, names: tuple[str, ...], ids: tuple[str, ...]) -> list[OptionItem]:
        response = await self.request("GET", path, params={"current": 1, "page_size": 200})
        return _options(_records(response.json()), names, ids)

    async def image(self, path: str) -> bytes:
        """Fetch a JPEG from a CRIP relative media path."""
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise CripError("CRIP_IMAGE_URL_INVALID")
        url = httpx.URL(self._url(path))
        if "\\" in path or url.fragment or url.path.startswith(("/um/", "/usm/", "/cb/log/")):
            raise CripError("CRIP_IMAGE_URL_INVALID")
        for attempt in range(2):
            try:
                response = await self.request("GET", path)
                break
            except httpx.TransportError as exc:
                if attempt:
                    raise CripError(f"CRIP_IMAGE_TRANSPORT_{type(exc).__name__}") from None
                await asyncio.sleep(0.1)
        content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
        if content_type != "image/jpeg" or not response.content.startswith(b"\xff\xd8\xff"):
            raise CripError("CRIP_IMAGE_INVALID")
        return response.content

    async def update_status(
        self,
        alarm: AlarmRecord,
        *,
        degree: int | None = None,
        archived: int | None = None,
        handle_status: int | None = None,
    ) -> dict[str, Any]:
        """Update one alarm's platform status using its stable data identifier."""
        writes: list[tuple[str, dict[str, Any]]] = []
        if archived is not None:
            if archived not in (0, 1):
                raise CripError("CRIP_ARCHIVED_INVALID")
            writes.append(("/gq/log/archived", {"archived": archived}))
        status = handle_status if handle_status is not None else degree
        if status is not None:
            if status not in (0, 1, 2, 3):
                raise CripError("CRIP_HANDLE_STATUS_INVALID")
            writes.append(("/gq/log/handle", {"handle_status": status}))
        if not writes:
            raise CripError("CRIP_STATUS_UPDATE_EMPTY")
        identifier = alarm.data_id or alarm.platform_id or alarm.alert_id
        if not identifier:
            raise CripError("ALARM_ID_MISSING")
        results = []
        for path, values in writes:
            response = await self.request(
                "POST", path, json={"snowflake_id_list": [str(identifier)], **values}
            )
            results.append({"path": path, "status_code": response.status_code})
        return {"alarm_id": alarm.alarm_id, "updates": results}

    def _url(self, path: str) -> str:
        return str(self.config.base).rstrip("/") + "/" + path.lstrip("/")
