import base64
import json

from crip import UpstreamError


PROMPT = (
    "结合报警描述和图片完成复核，只返回 JSON。格式必须是 "
    '{"verdict":"positive|negative|uncertain","confidence":0.0,"box":null}。'
    "box 使用 left、top、right、bottom 的 0 到 1 归一化坐标。"
)
VALID_VERDICTS = {"positive", "negative", "uncertain"}


def _invalid():
    raise UpstreamError("ALIBABA_RESPONSE_INVALID")


def _content(payload):
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        _invalid()
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str):
        _invalid()
    content = content.strip()
    if content.startswith("```"):
        content = content.strip("`").removeprefix("json").strip()
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        _invalid()


def _box(value):
    if value is None:
        return None
    sides = ("left", "top", "right", "bottom")
    if not isinstance(value, dict) or any(side not in value for side in sides):
        return None
    try:
        box = {side: value[side] for side in ("left", "top", "right", "bottom")}
        if any(type(item) not in (int, float) or not 0 <= item <= 1 for item in box.values()):
            return None
        if box["left"] >= box["right"] or box["top"] >= box["bottom"]:
            return None
        return box
    except (KeyError, TypeError):
        return None


def parse(payload):
    result = _content(payload)
    if not isinstance(result, dict) or result.get("verdict") not in VALID_VERDICTS:
        _invalid()
    confidence = result.get("confidence")
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
        _invalid()
    box = _box(result.get("box"))
    return {
        "verdict": result["verdict"],
        "confidence": confidence,
        "box": box,
        "box_used": result["verdict"] == "positive" and box is not None,
        "raw": payload,
    }


async def analyze(client, config, key, photo, alarm):
    body = {
        "model": config.alibaba_model,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": f"报警描述：{alarm}\n{PROMPT}"},
                {"type": "image_url", "image_url": {
                    "url": f"data:image/jpeg;base64,{base64.b64encode(photo).decode()}"
                }},
            ],
        }],
        "temperature": 0,
    }
    response = await client.post(
        config.alibaba_endpoint, headers={"Authorization": f"Bearer {key}"}, json=body
    )
    if not response.is_success:
        raise UpstreamError(f"ALIBABA_HTTP_{response.status_code}")
    try:
        return parse(response.json())
    except (ValueError, TypeError):
        _invalid()
