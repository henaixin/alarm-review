import asyncio
import hashlib
import hmac
import logging
from dataclasses import dataclass, field

import httpx
from config import UA
from sm2 import sm2_encrypt_b64

logger = logging.getLogger(__name__)


class UpstreamError(Exception):
    pass


@dataclass
class SearchStats:
    scanned: int = 0
    alert_types: dict[str, None] = field(default_factory=dict)


def alarm_key(row):
    """Return the canonical alarm identifier in its original platform type."""
    for name in ("data_id", "id", "alert_id"):
        value = row.get(name)
        if value not in (None, ""):
            return value
    return None


def tags(row):
    return {
        str(value)
        for value in (
            row.get("analysis_job_name"),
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


ALGORITHM_IDS = ("algorithm_id", "uuid", "id")
TASK_IDS = ("id", "job_id", "uuid")


def _items(rows, name_keys, id_keys=ALGORITHM_IDS):
    """Normalize platform rows to [{id, name}], dropping duplicates and nameless rows."""
    out, seen = [], set()
    for row in rows:
        name = next((row[k] for k in (*name_keys, "name") if row.get(k)), None)
        ident = next((row[k] for k in id_keys if row.get(k)), name)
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
            out.update(
                str(v)
                for k, v in value.items()
                if v and k in ("algorithm_id", "id", "uuid", "algorithm_name", "name")
            )
        elif value not in (None, ""):
            out.add(str(value))
    return out


def _algorithm_label(value):
    return "烟火" if value in ("烟火识别", "烟火检测") else value


def row_matches(row, query):
    if query.camera and query.camera not in {
        str(row.get(n, "")) for n in ("camera_uuid", "camera_id", "camera_name")
    }:
        return False
    wanted = {v for v in (query.algorithm, query.algorithm_id, query.algorithm_name) if v}
    have = _names(row.get("algorithms"))
    have.update(
        str(row[k])
        for k in ("alert_type", "analysis_job_name", "analysis_job_id", "analysis_job_uuid")
        if row.get(k) not in (None, "")
    )
    labels = {_algorithm_label(value) for value in have}
    if wanted and not any(
        value in have if value.isdigit() else
        any(label in candidate or candidate in label for candidate in labels)
        for value in wanted
        for label in (_algorithm_label(value),)
    ):
        return False
    wanted = {v for v in (query.task, query.task_id, query.task_name) if v}
    jobs = {
        str(row.get(n, "")) for n in ("analysis_job_name", "analysis_job_id", "analysis_job_uuid")
    }
    return not wanted or bool(wanted & jobs)


def _server_id(value):
    return int(value) if value.isdigit() else value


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

    async def search_total(self, query, *, stats=None, alert_id=None):
        """Return (matched rows, platform total of unfiltered log entries)."""
        algorithm = query.algorithm_id or query.algorithm
        task = query.task_id or query.task
        filtered = bool(
            algorithm or task or query.camera or query.algorithm_name or query.task_name or alert_id
        )
        body = {"page_size": 200 if filtered else 100}
        for name in ("start_date", "end_date", "log_type"):
            value = getattr(query, name)
            if value:
                body[name] = value
        if query.algorithm_id or (algorithm and algorithm.isdigit()):
            body["algorithm_ids"] = [_server_id(algorithm)]
        if task:
            body["analysis_job_ids"] = [_server_id(task)]

        matches = []
        semaphore = asyncio.Semaphore(8)

        async def fetch(page_number):
            async with semaphore:
                response = await self.request(
                    "POST", "/cb/log/search", json={**body, "current": page_number}
                )
            return response.json()

        def collect(page):
            if stats is not None:
                stats.scanned += 1
            for row in page:
                if stats is not None and len(stats.alert_types) < 20 and row.get("alert_type"):
                    stats.alert_types[str(row["alert_type"])] = None
                # The CLI's --alert-id selector expects the log id when present.
                if alert_id and str(row.get("id") or row.get("alert_id")) != alert_id:
                    continue
                if not row_matches(row, query):
                    continue
                matches.append(row)
                if len(matches) == limit:
                    return True
            return False

        limit = 1 if alert_id else query.limit
        try:
            payload = await fetch(1)
        except UpstreamError as e:
            if str(e) != "CRIP_REQUEST_HTTP_400" or not (
                "algorithm_ids" in body or "analysis_job_ids" in body
            ):
                raise
            body.pop("algorithm_ids", None)
            body.pop("analysis_job_ids", None)
            payload = await fetch(1)

        total = payload.get("total", 0) if isinstance(payload, dict) else 0
        size = payload.get("page_size", body["page_size"]) if isinstance(payload, dict) else 0
        page = _records(payload)
        if collect(page) or not size:
            return matches, total

        if not filtered:
            for current in range(2, 51):
                if not page or (current - 1) * size >= (total or 0):
                    break
                payload = await fetch(current)
                page = _records(payload)
                if isinstance(payload, dict):
                    total = payload.get("total", total)
                    size = payload.get("page_size", body["page_size"])
                else:
                    size = 0
                if collect(page) or not size:
                    break
            return matches, total

        last_page = min(query.max_pages, ((total or 0) + size - 1) // size)
        pending = {
            current: asyncio.create_task(fetch(current))
            for current in range(2, min(last_page, 9) + 1)
        }
        try:
            for current in range(2, last_page + 1):
                payload = await pending[current]
                del pending[current]
                if collect(_records(payload)):
                    break
                if current + 8 <= last_page:
                    pending[current + 8] = asyncio.create_task(fetch(current + 8))
        finally:
            for task in pending.values():
                task.cancel()
            if pending:
                await asyncio.gather(*pending.values(), return_exceptions=True)
        return matches, total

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
        return _items(rows, ("job_name", "task_name", "analysis_job_name"), TASK_IDS)

    async def update_status(self, row, degree=None, archived=None, path=None):
        """Write status for ONE alert; the platform keys on data_id via snowflake_id_list.

        Archived and handled are separate endpoints: /gq/log/archived takes
        {snowflake_id_list, archived}, /gq/log/handle takes {snowflake_id_list, handle_status}.
        """
        snowflake = alarm_key(row)
        if snowflake is None:
            raise UpstreamError("ALERT_ID_REQUIRED")
        writes = [(path or "/gq/log/archived", {"archived": 1 if archived is None else archived})]
        if degree is not None:
            writes.append(("/gq/log/handle", {"handle_status": degree}))
        response = None
        for p, extra in writes:
            token = await self.session()
            response = await self.client.post(
                self.config.base + p,
                headers={"Authorization": f"Bearer {token}", "User-Agent": UA},
                json={"snowflake_id_list": [snowflake], **extra},
            )
            logger.info(
                "status-write %s %s HTTP %s",
                p,
                ", ".join(sorted(extra)),
                response.status_code,
            )
            if not response.is_success:
                raise UpstreamError(f"CRIP_STATUS_FAILED {p} HTTP {response.status_code}")
        return response

    async def image(self, path):
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise UpstreamError("CRIP_IMAGE_URL_INVALID")
        url = httpx.URL(self.config.base + path)
        if "\\" in path or url.fragment or url.path.startswith(("/um/", "/usm/", "/cb/log/")):
            raise UpstreamError("CRIP_IMAGE_URL_INVALID")
        # The CRIP media endpoint sometimes drops the connection mid-handshake; retry once.
        for attempt in range(2):
            try:
                response = await self.request("GET", path)
                break
            except httpx.TransportError as e:
                if attempt:
                    raise UpstreamError(f"CRIP_IMAGE_TRANSPORT {type(e).__name__}") from None
                await asyncio.sleep(0.5)
        if response.headers.get("content-type", "").split(";")[
            0
        ].lower() != "image/jpeg" or not is_jpeg(response.content):
            raise UpstreamError("CRIP_IMAGE_INVALID")
        return response.content
