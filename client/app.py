from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

ROOT = Path(__file__).parent
app = FastAPI(title="CRIP 告警复核客户端")

_SAMPLE_ALARMS = [
    {
        "alarm_id": "demo-1001",
        "created_at": "2026-12-18 09:30:00",
        "camera": {"id": "cam-1", "name": "展厅右"},
        "algorithm": {"id": "alg-1", "name": "人员入侵识别"},
        "task": {"id": "task-1", "name": "默认任务"},
        "alert_type": "人员入侵识别",
        "image_available": True,
        "platform_status": {"degree": 3, "handle_status": 0, "archived": 0},
        "local_status": {"ai": "not_analyzed", "human_review": "pending"},
    },
    {
        "alarm_id": "demo-1002",
        "created_at": "2026-12-18 09:28:00",
        "camera": {"id": "cam-2", "name": "仓库入口"},
        "algorithm": {"id": "alg-2", "name": "烟火识别"},
        "task": {"id": "task-1", "name": "默认任务"},
        "alert_type": "烟火识别",
        "image_available": True,
        "platform_status": {"degree": 1, "handle_status": 1, "archived": 0},
        "local_status": {"ai": "completed", "human_review": "pending"},
    },
]


@app.get("/", response_class=HTMLResponse)
async def index():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/api/alarms")
async def alarms(
    camera_id: str | None = Query(default=None),
    algorithm_id: str | None = Query(default=None),
    alert_type: str | None = Query(default=None),
    human_review: str | None = Query(default=None),
):
    rows = _SAMPLE_ALARMS
    if camera_id:
        rows = [row for row in rows if row["camera"]["id"] == camera_id]
    if algorithm_id:
        rows = [row for row in rows if row["algorithm"]["id"] == algorithm_id]
    if alert_type:
        rows = [row for row in rows if row["alert_type"] == alert_type]
    if human_review:
        rows = [row for row in rows if row["local_status"]["human_review"] == human_review]
    return {"items": rows, "total": len(rows), "page": 1, "page_size": len(rows)}
