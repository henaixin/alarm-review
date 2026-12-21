import base64
import json
from io import BytesIO
from uuid import uuid4

from config import ProviderSettings
from crip import UpstreamError
from PIL import Image, UnidentifiedImageError

PRESENT = "结合 {alarm} 的报警描述，查看 {photo} 抓拍图，判断是否出现与描述一致的目标或行为。"
BOX = "在 {photo} 中圈住 {alarm} 描述的最能支持报警的可见目标，坐标归一化至 0–1。"
MAX_SIDE = 1280
MIN_SIDE = 640


def normalize_photo(photo):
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
            (max(1, round(width * scale)), max(1, round(height * scale))), Image.LANCZOS
        )
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def probability(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise UpstreamError("TYPESAFE_RESPONSE_INVALID")
    return value


def parse(payload, config):
    answers = payload["answers"]
    score = probability(answers["target_present"]["noul"])
    verdict = "uncertain"
    if score >= config.positive:
        verdict = "positive"
    elif score <= config.negative:
        verdict = "negative"
    result = answers.get("target_box") or {}
    box = result.get("box")
    if box is not None:
        box = {side: probability(box[side]) for side in ("left", "top", "right", "bottom")}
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


def questions_for(model):
    questions = {
        "target_present": {
            "type": "noul",
            "instructions": PRESENT,
            "criteria": {"true": "图中有清楚证据支持报警", "false": "图中无证据支持报警"},
        }
    }
    if model == "jev-1.14.0":
        questions["target_box"] = {"type": "box", "instructions": BOX}
    choice_criteria = {
        "target_visible": "报警目标可见",
        "normal_activity": "正常活动",
        "low_quality": "画面质量不足",
        "wrong_scene": "画面与报警场景不符",
    }
    if choice_criteria:
        questions["scene"] = {
            "type": "choice",
            "instructions": "结合 {alarm}，选择最符合 {photo} 抓拍图的场景。",
            "criteria": choice_criteria,
        }
    return questions


async def analyze(client, config, provider, photo, alarm, provider_name="typesafe"):
    if not isinstance(provider, ProviderSettings) or not provider.configured:
        raise UpstreamError("TYPESAFE_CONFIG_REQUIRED")
    asset_id = str(uuid4())
    image_base64 = base64.b64encode(normalize_photo(photo)).decode()
    if provider_name == "alibaba":
        body = {
            "model": provider.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": alarm},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"},
                        },
                    ],
                }
            ],
        }
    else:
        body = {
            "model": provider.model,
            "state": {"photo": asset_id, "alarm": alarm},
            "assets": {
                asset_id: {
                    "type": "image",
                    "format": "jpg",
                    "data_base64": image_base64,
                }
            },
            "questions": questions_for(provider.model),
        }
    response = await client.post(
        provider.endpoint,
        headers={"Authorization": f"Bearer {provider.api_key}"},
        json=body,
    )
    if not response.is_success:
        raise UpstreamError(f"TYPESAFE_HTTP_{response.status_code}")
    try:
        payload = response.json()
        if provider_name == "alibaba":
            content = payload["choices"][0]["message"]["content"]
            if isinstance(content, str):
                payload = json.loads(content)
        return parse(payload, config)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise UpstreamError("TYPESAFE_RESPONSE_INVALID") from None


def alarm_description(row):
    return " / ".join(
        str(row.get(field) or "") for field in ("alert_type", "analysis_job_name", "algorithms")
    )
