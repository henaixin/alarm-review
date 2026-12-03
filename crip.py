import asyncio
import hashlib
import hmac

import httpx
from config import UA
from sm2 import sm2_encrypt_b64


class UpstreamError(Exception):
    pass


def tags(row):
    return {
        str(value)
        for value in (
            row.get("analysis_job_name"),
            row.get("alert_type"),
            *(row.get("algorithms") or []),
        )
        if value is not None and value != ""
    }


def _records(payload):
    """Tolerantly extract a list of dict records from assorted platform payload shapes."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("data", "result", "records", "items", "list", "rows"):
        value = payload.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
        if isinstance(value, dict):
            found = _records(value)
            if found:
                return found
    return []


def _items(rows, name_keys):
    """Normalize platform rows to [{id, name}], dropping duplicates and nameless rows."""
    out, seen = [], set()
    for row in rows:
        name = next((row[k] for k in (*name_keys, "name") if row.get(k)), None)
        ident = next((row[k] for k in ("algorithm_id", "uuid", "id", "job_id") if row.get(k)), name)
        if name is None and ident is None:
            continue
        name = str(name if name is not None else ident)
        ident = str(ident)
        if ident not in seen:
            seen.add(ident)
            out.append({"id": ident, "name": name})
    return out


def _names(values):
    out = set()
    for value in values or []:
        if isinstance(value, dict):
            out.update(str(v) for k, v in value.items() if v and k in ("id", "uuid", "name"))
        elif value not in (None, ""):
            out.add(str(value))
    return out


def row_matches(row, query):
    if query.camera and query.camera not in {
        str(row.get(n, "")) for n in ("camera_uuid", "camera_id", "camera_name")
    }:
        return False
    if query.algorithm and query.algorithm not in _names(row.get("algorithms")):
        return False
    if query.task and query.task not in {
        str(row.get(n, "")) for n in ("analysis_job_name", "analysis_job_id", "analysis_job_uuid")
    }:
        return False
    return not (query.alert_type and query.alert_type != str(row.get("alert_type", "")))


def is_jpeg(content):
    return content.startswith(b"\xff\xd8\xff") and content.endswith(b"\xff\xd9")


class Crip:
    def __init__(self, config, client):
        self.config = config
        self.client = client
        self.token = None
        self.lock = asyncio.Lock()

    async def login(self):
        if not self.config.crip_configured:
            raise UpstreamError("CRIP_CONFIG_REQUIRED")
        fingerprint = hmac.digest(
            self.config.fingerprint_key.encode(), UA.encode(), hashlib.sha256
        ).hex()
        key = await self.client.get(
            self.config.base + "/um/get_public_key",
            headers={
                "User-Agent": UA,
                "X-Fingerprint": fingerprint,
            },
        )
        if not key.is_success:
            raise UpstreamError(f"CRIP_PUBLIC_KEY_HTTP_{key.status_code}")
        try:
            encrypted = sm2_encrypt_b64(key.json()["public_key"], self.config.password)
        except (ValueError, KeyError, TypeError):
            raise UpstreamError("CRIP_PUBLIC_KEY_INVALID") from None
        response = await self.client.post(
            self.config.base + "/um/user/login",
            headers={"User-Agent": UA},
            json={
                "username": self.config.username,
                "password": encrypted,
            },
        )
        if not response.is_success:
            raise UpstreamError(f"CRIP_LOGIN_HTTP_{response.status_code}")
        payload = response.json()
        token = payload.get("user_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise UpstreamError("CRIP_LOGIN_REJECTED")
        return token

    async def session(self, rejected=None):
        async with self.lock:
            if self.token is None or self.token == rejected:
                self.token = await self.login()
            return self.token

    async def request(self, method, path, **kwargs):
        token = await self.session()
        for attempt in range(2):
            response = await self.client.request(
                method,
                self.config.base + path,
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": UA,
                },
                **kwargs,
            )
            if response.status_code != 401 or attempt:
                break
            token = await self.session(token)
        if not response.is_success:
            raise UpstreamError(f"CRIP_REQUEST_HTTP_{response.status_code}")
        return response

    async def search(self, query):
        return (await self.search_total(query))[0]

    async def search_total(self, query):
        """Return (matched rows, platform total of unfiltered log entries)."""
        body = {"current": 1, "page_size": 100}
        for name in ("start_date", "end_date", "log_type"):
            value = getattr(query, name)
            if value:
                body[name] = value
        matches = []
        total = 0
        while True:
            response = await self.request("POST", "/cb/log/search", json=body)
            payload = response.json()
            page = _records(payload)
            total = payload.get("total", total) if isinstance(payload, dict) else total
            for row in page:
                if not isinstance(row, dict) or not row_matches(row, query):
                    continue
                matches.append(row)
                if len(matches) == query.limit:
                    return matches, total
            size = payload.get("page_size", 100) if isinstance(payload, dict) else 0
            # Cap scanning at 50 pages so a rare local filter cannot walk the whole platform log.
            if (
                not page
                or not size
                or body["current"] >= 50
                or body["current"] * size >= (total or 0)
            ):
                return matches, total
            body["current"] += 1

    async def _paged(self, method, path):
        rows = []
        page = 1
        while True:
            args = {"current": page, "page_size": 200}
            kwargs = {"json": args} if method == "POST" else {"params": args}
            payload = (await self.request(method, path, **kwargs)).json()
            chunk = _records(payload)
            rows.extend(chunk)
            total = payload.get("total") if isinstance(payload, dict) else None
            if not chunk or not isinstance(total, int) or page * 200 >= total or page >= 50:
                return rows
            page += 1

    async def cameras(self):
        return await self._paged("GET", "/usm/camera/list")

    async def algorithms(self):
        """Platform algorithm list as [{id, name}]; raises UpstreamError if both endpoints fail."""
        error = None
        # Real platform serves these via GET (POST gives 405); POST kept as a fallback.
        for method in ("GET", "POST"):
            for path in ("/am/algorithm/installed/list", "/am/algorithm/library/list"):
                try:
                    rows = _items(await self._paged(method, path), ("algorithm_name", "algo_name"))
                except (UpstreamError, ValueError) as e:
                    error = e
                    continue
                if rows:
                    return rows
        if error:
            raise UpstreamError(str(error))
        return []

    async def tasks(self):
        rows = await self._paged("GET", "/vam/stream/jobs")
        return _items(rows, ("job_name", "task_name", "analysis_job_name"))

    async def image(self, path):
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise UpstreamError("CRIP_IMAGE_URL_INVALID")
        url = httpx.URL(self.config.base + path)
        if "\\" in path or url.fragment or url.path.startswith(("/um/", "/usm/", "/cb/log/")):
            raise UpstreamError("CRIP_IMAGE_URL_INVALID")
        response = await self.request("GET", path)
        if response.headers.get("content-type", "").split(";")[
            0
        ].lower() != "image/jpeg" or not is_jpeg(response.content):
            raise UpstreamError("CRIP_IMAGE_INVALID")
        return response.content
