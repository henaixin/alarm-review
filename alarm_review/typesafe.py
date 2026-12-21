"""TypeSafe image analysis adapter for the current review service."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from io import BytesIO
from typing import Any
from uuid import uuid4

import httpx
from PIL import Image, UnidentifiedImageError

ENDPOINT = "https://api.apikey.fan/v1/systemone"
MODELS = ("jev-latest", "jev-1.14.0", "jev-1.13.0")
MODEL = "jev-latest"
MAX_SIDE = 1280
MIN_SIDE = 640


class TypeSafeError(RuntimeError):
    """An expected TypeSafe request or response error."""


def error_summary(status_code: int, payload: object = None) -> str:
    """Return a bounded provider error without echoing credentials or response bodies."""
    code = ""
    if isinstance(payload, dict):
        value = payload.get("code") or payload.get("error")
        if isinstance(value, str):
            code = value[:80]
    suffix = f"_{code}" if code and code.isascii() and code.replace("_", "").isalnum() else ""
    return f"TYPESAFE_HTTP_{status_code}{suffix}"


def normalize_photo(photo: bytes) -> bytes:
    try:
        image = Image.open(BytesIO(photo)).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return photo
    width, height = image.size
    scale = min(MAX_SIDE / max(width, height), 1.0)
    if min(width, height) * scale < MIN_SIDE:
        scale = MIN_SIDE / min(width, height)
    if scale != 1.0:
        image = image.resize(
            (max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.LANCZOS
        )
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def _probability(value: Any) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise TypeSafeError("TYPESAFE_RESPONSE_INVALID")
    return float(value)


def parse_result(payload: dict[str, Any], positive: float = 0.7, negative: float = 0.3) -> dict[str, Any]:
    try:
        answers = payload["answers"]
        score = _probability(answers["target_present"]["noul"])
    except (KeyError, TypeError):
        raise TypeSafeError("TYPESAFE_RESPONSE_INVALID") from None
    verdict = "positive" if score >= positive else "negative" if score <= negative else "uncertain"
    raw_box = (answers.get("target_box") or {}).get("box")
    box = None
    if raw_box is not None:
        try:
            box = {side: _probability(raw_box[side]) for side in ("left", "top", "right", "bottom")}
        except (KeyError, TypeError):
            raise TypeSafeError("TYPESAFE_RESPONSE_INVALID") from None
        if box["left"] >= box["right"] or box["top"] >= box["bottom"]:
            box = None
    scene = answers.get("scene") or {}
    return {
        "verdict": verdict,
        "confidence": 1 - score if verdict == "negative" else score,
        "target_score": score,
        "box": box,
        "box_used": verdict == "positive" and box is not None,
        "scene": scene.get("choice"),
        "scene_confidence": scene.get("confidence"),
        "raw": payload,
    }


def _description(alarm: Any) -> str:
    return " / ".join(
        str(value or "")
        for value in (alarm.alert_type, alarm.task_name, alarm.algorithm_name)
    )


PhotoProvider = Callable[[Any], Awaitable[bytes]]


class TypeSafeAdapter:
    def __init__(self, client: httpx.AsyncClient, api_key: str, *, endpoint: str = ENDPOINT,
                 model: str = MODEL, positive: float = 0.7, negative: float = 0.3):
        self.client = client
        self.api_key = api_key
        self.endpoint = endpoint
        self.model = model
        self.positive = positive
        self.negative = negative

    def analyzer(self, photo_provider: PhotoProvider):
        async def analyze(alarm: Any) -> dict[str, Any]:
            photo = await photo_provider(alarm)
            asset_id = str(uuid4())
            body: dict[str, Any] = {
                "model": self.model,
                "state": {"photo": asset_id, "alarm": _description(alarm)},
                "assets": {asset_id: {"type": "image", "format": "jpg",
                    "data_base64": base64.b64encode(normalize_photo(photo)).decode()}},
                "questions": {
                    "target_present": {
                        "type": "noul", "instructions": "判断图片中是否存在报警描述的目标。",
                        "criteria": {"true": "有清楚证据支持报警", "false": "没有证据支持报警"},
                    },
                },
            }
            if self.model == "jev-1.14.0":
                body["questions"]["target_box"] = {
                    "type": "box", "instructions": "圈出最能支持报警的目标。"
                }
            response = await self.client.post(
                self.endpoint, headers={"Authorization": f"Bearer {self.api_key}"}, json=body
            )
            if not response.is_success:
                try:
                    payload = response.json()
                except (ValueError, TypeError):
                    payload = None
                raise TypeSafeError(error_summary(response.status_code, payload))
            return parse_result(response.json(), self.positive, self.negative)

        return analyze
