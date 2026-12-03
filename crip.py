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
            headers={"User-Agent": "coglink-edge/1.0 (crip_call)"},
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
        body = {"current": 1, "page_size": query.limit}
        for name in ("start_date", "end_date", "log_type"):
            value = getattr(query, name)
            if value:
                body[name] = value
        matches = []
        total = 0
        while True:
            response = await self.request("POST", "/cb/log/search", json=body)
            payload = response.json()
            page = payload["data"]
            total = payload.get("total", total)
            for row in page:
                if query.camera and query.camera not in {
                    str(row.get(name, "")) for name in ("camera_uuid", "camera_id", "camera_name")
                }:
                    continue
                if query.algorithm and query.algorithm not in tags(row):
                    continue
                if query.log_type and query.log_type != str(row.get("alert_type", "")):
                    continue
                matches.append(row)
                if len(matches) == query.limit:
                    return matches, total
            if (
                not page
                or body["current"] * payload.get("page_size", query.limit) >= payload["total"]
            ):
                return matches, total
            body["current"] += 1

    async def cameras(self):
        response = await self.request(
            "GET", "/usm/camera/list", params={"current": 1, "page_size": 200}
        )
        return response.json()["data"]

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
