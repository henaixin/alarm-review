import base64
from uuid import uuid4

from config import MODEL
from crip import UpstreamError

PRESENT = "结合 {alarm} 的报警描述，查看 {photo} 抓拍图，判断是否出现与描述一致的目标或行为。"
BOX = "在 {photo} 中圈住 {alarm} 描述的最能支持报警的可见目标，坐标归一化至 0–1。"
ENDPOINT = "https://api.apikey.fan/v1/systemone"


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


async def analyze(client, config, key, photo, alarm):
    asset_id = str(uuid4())
    body = {
        "model": MODEL,
        "state": {"photo": asset_id, "alarm": alarm},
        "assets": {
            asset_id: {
                "type": "image",
                "format": "jpg",
                "data_base64": base64.b64encode(photo).decode(),
            }
        },
        "questions": {
            "target_present": {
                "type": "noul",
                "instructions": PRESENT,
                "criteria": {"true": "图中有清楚证据支持报警", "false": "图中无证据支持报警"},
            },
            "target_box": {
                "type": "box",
                "instructions": BOX,
            },
            "scene": {
                "type": "choice",
                "instructions": "结合 {alarm}，选择最符合 {photo} 抓拍图的场景。",
                "criteria": {
                    "target_visible": "报警目标可见",
                    "normal_activity": "正常活动",
                    "low_quality": "画面质量不足",
                    "wrong_scene": "画面与报警场景不符",
                },
            },
        },
    }
    response = await client.post(ENDPOINT, headers={"Authorization": f"Bearer {key}"}, json=body)
    if not response.is_success:
        raise UpstreamError(f"TYPESAFE_HTTP_{response.status_code}")
    try:
        return parse(response.json(), config)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise UpstreamError("TYPESAFE_RESPONSE_INVALID") from None


def alarm_description(row):
    return " / ".join(
        str(row.get(field) or "") for field in ("alert_type", "analysis_job_name", "algorithms")
    )
