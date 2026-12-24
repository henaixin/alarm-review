"""Alibaba DashScope compatible review provider."""

from __future__ import annotations

import base64
import json
from typing import Any

from .crip import CripError
from .openai_compatible import OpenAICompatibleAdapter
from .typesafe import DEFAULT_NEGATIVE_THRESHOLD, DEFAULT_POSITIVE_THRESHOLD, validate_thresholds

PROMPT = (
    "结合报警描述和图片完成复核，只返回 JSON。格式必须是 "
    '{"verdict":"positive|negative|uncertain","confidence":0.0,"box":null}。'
    "box 使用 left、top、right、bottom 的 0 到 1 归一化坐标。"
)
VALID_VERDICTS = {"positive", "negative", "uncertain"}
ALIBABA_MODELS = ("qwen-vl-max", "qwen-vl-plus", "qwen-vl-max-latest")


def _invalid() -> None:
    raise CripError("ALIBABA_RESPONSE_INVALID")


def _content(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        _invalid()
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        _invalid()
    content = content.strip()
    if content.startswith("```"):
        content = content[3:].removeprefix("json")
        content = content.removesuffix("```").strip()
    try:
        result = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        _invalid()
    if not isinstance(result, dict):
        _invalid()
    return result


def _box(value: Any) -> dict[str, float] | None:
    if value is None:
        return None
    sides = ("left", "top", "right", "bottom")
    if not isinstance(value, dict) or any(side not in value for side in sides):
        return None
    if any(type(value[side]) not in (int, float) or not 0 <= value[side] <= 1 for side in sides):
        return None
    box = {side: float(value[side]) for side in sides}
    if box["left"] >= box["right"] or box["top"] >= box["bottom"]:
        return None
    return box


def parse_result(
    payload: dict[str, Any],
    positive: float = DEFAULT_POSITIVE_THRESHOLD,
    negative: float = DEFAULT_NEGATIVE_THRESHOLD,
) -> dict[str, Any]:
    positive, negative = validate_thresholds(positive, negative)
    result = _content(payload)
    if result.get("verdict") not in VALID_VERDICTS:
        _invalid()
    confidence = result.get("confidence")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        _invalid()
    if "box" not in result:
        _invalid()
    box = _box(result["box"])
    confidence = float(confidence)
    if result["verdict"] == "uncertain":
        target_score = None
        verdict = "uncertain"
    else:
        target_score = confidence if result["verdict"] == "positive" else 1 - confidence
        verdict = (
            "positive" if target_score >= positive
            else "negative" if target_score <= negative else "uncertain"
        )
    return {
        "verdict": verdict,
        "confidence": confidence,
        "target_score": target_score,
        "box": box,
        "box_used": verdict == "positive" and box is not None,
        "raw": payload,
    }


class AlibabaAdapter(OpenAICompatibleAdapter):
    http_error_prefix = "ALIBABA_HTTP"
    invalid_response_code = "ALIBABA_RESPONSE_INVALID"

    def __init__(self, client, key: str, endpoint: str, model: str,
                 positive: float = DEFAULT_POSITIVE_THRESHOLD,
                 negative: float = DEFAULT_NEGATIVE_THRESHOLD):
        super().__init__(client, key, endpoint, model)
        self.positive, self.negative = validate_thresholds(positive, negative)

    def build_body(self, photo: bytes, alarm: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": f"报警描述：{alarm}\n{PROMPT}"},
                    {"type": "image_url", "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(photo).decode()
                    }},
                ],
            }],
            "temperature": 0,
        }

    def parse_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        return parse_result(payload, self.positive, self.negative)
