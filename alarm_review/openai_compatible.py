"""Shared transport for OpenAI-compatible review providers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .crip import CripError

PhotoProvider = Callable[[Any], Awaitable[bytes]]


class OpenAICompatibleAdapter:
    """Build and send a Chat Completions request for a review provider."""

    http_error_prefix = "OPENAI_COMPATIBLE_HTTP"
    invalid_response_code = "OPENAI_COMPATIBLE_RESPONSE_INVALID"

    def __init__(self, client: httpx.AsyncClient, key: str, endpoint: str, model: str):
        self.client = client
        self.key = key
        self.endpoint = endpoint
        self.model = model

    def build_body(self, photo: bytes, alarm: str) -> dict[str, Any]:
        raise NotImplementedError

    def parse_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def analyzer(self, photo_provider: PhotoProvider):
        async def analyze(alarm: Any) -> dict[str, Any]:
            photo = await photo_provider(alarm)
            try:
                response = await self.client.post(
                    self.endpoint,
                    headers={"Authorization": f"Bearer {self.key}"},
                    json=self.build_body(photo, self._description(alarm)),
                )
            except httpx.InvalidURL:
                raise
            except httpx.HTTPError as error:
                raise CripError(f"{self.http_error_prefix}_NETWORK") from error
            if not response.is_success:
                raise CripError(f"{self.http_error_prefix}_{response.status_code}")
            try:
                payload = response.json()
            except (ValueError, TypeError):
                raise CripError(self.invalid_response_code) from None
            return self.parse_response(payload)

        return analyze

    @staticmethod
    def _description(alarm: Any) -> str:
        return " / ".join(
            str(value or "")
            for value in (alarm.alert_type, alarm.task_name, alarm.algorithm_name)
        )
