import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from alarm_review.crip import CripAdapter, CripError
from alarm_review.batch_scheduler import BatchScheduler
from alarm_review.domain import AlarmRecord
from alarm_review.query import AlarmQueryService
from alarm_review.review import ReviewService
from alarm_review.runtime import Runtime, RuntimeConfig, create_runtime
from alarm_review.status import StatusService
from alarm_review.typesafe import DEFAULT_NEGATIVE_THRESHOLD, DEFAULT_POSITIVE_THRESHOLD
from alarm_review.storage import LocalStore

ROOT = Path(__file__).parent
app = FastAPI(title="CRIP 告警复核客户端")
STATIC_ROOT = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_ROOT), name="static")
bootstrap_config_path = Path(os.getenv(
    "ALARM_REVIEW_CONFIG", Path(sys.executable).resolve().parent / "config.yaml"
))
try:
    runtime_config = RuntimeConfig.from_file(bootstrap_config_path) if bootstrap_config_path.exists() else RuntimeConfig.from_env()
except (OSError, ValueError, TypeError, KeyError):
    runtime_config = RuntimeConfig.from_env()
store = LocalStore(runtime_config.database)
runtime: Runtime = create_runtime(runtime_config)
review_service = runtime.review
crip_adapter: CripAdapter = runtime.crip
query_service = AlarmQueryService(crip_adapter, store)
_scheduler: BatchScheduler | None = None


def scheduler() -> BatchScheduler:
    global _scheduler
    if _scheduler is None or _scheduler.store is not store:
        if _scheduler is not None:
            _scheduler.stop()
        _scheduler = BatchScheduler(
            store,
            review_service.analyzer,
            analyzer_factory=review_service.analyzer_for_thresholds,
            status_service=StatusService(crip_adapter, store),
        )
    return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.stop()
        _scheduler = None


@app.on_event("startup")
async def start_batch_scheduler():
    scheduler().start()


@app.on_event("shutdown")
async def stop_batch_scheduler():
    stop_scheduler()


class BatchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    filters: dict[str, Any] | None = None


class BatchPreview(BaseModel):
    filters: dict[str, Any] = Field(default_factory=dict)


class BatchItems(BaseModel):
    alarms: list[dict] = Field(min_length=1, max_length=500)


class ReviewRequest(BaseModel):
    verdict: Literal["positive", "negative", "uncertain"]
    note: str = Field(default="", max_length=2000)
    source: str = Field(default="client", min_length=1, max_length=80)
    alarm: dict | None = None


class ProviderInput(BaseModel):
    api_key: str = Field(default="", max_length=1000)
    model: str = Field(default="", max_length=200)
    endpoint: str = Field(default="", max_length=1000)


class ConnectionConfig(BaseModel):
    base_url: str = Field(min_length=1, max_length=500)
    username: str = Field(default="admin", max_length=200)
    password: str = Field(default="", max_length=500)
    provider: Literal["typesafe", "alibaba"] | None = None
    providers: dict[Literal["typesafe", "alibaba"], ProviderInput] = Field(default_factory=dict)
    positive_threshold: float | None = Field(default=None, ge=0, le=1)
    negative_threshold: float | None = Field(default=None, ge=0, le=1)


def config_path() -> Path:
    configured = os.getenv("ALARM_REVIEW_CONFIG")
    if configured:
        return Path(configured)
    return Path(sys.executable).resolve().parent / "config.yaml"


def apply_connection_config(values: ConnectionConfig) -> None:
    global store, review_service, crip_adapter, runtime, runtime_config, query_service
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    payload = payload or {}
    platform = {**(payload.get("platform") or {}), "base_url": values.base_url,
                "username": values.username}
    if values.password:
        platform["password"] = values.password
    payload["platform"] = platform
    existing_ai = payload.get("ai") or {}
    ai = {"provider": values.provider or existing_ai.get("provider", "typesafe")}
    ai["positive_threshold"] = (
        values.positive_threshold
        if values.positive_threshold is not None
        else float(existing_ai.get("positive_threshold", DEFAULT_POSITIVE_THRESHOLD))
    )
    ai["negative_threshold"] = (
        values.negative_threshold
        if values.negative_threshold is not None
        else float(existing_ai.get("negative_threshold", DEFAULT_NEGATIVE_THRESHOLD))
    )
    existing = existing_ai.get("providers") or {}
    providers = {}
    for name in ("typesafe", "alibaba"):
        submitted = values.providers.get(name)
        saved = existing.get(name) if isinstance(existing, dict) else {}
        saved = saved if isinstance(saved, dict) else {}
        if submitted is None:
            submitted = ProviderInput()
        provider = {
            "model": submitted.model or str(saved.get("model") or ("jev-latest" if name == "typesafe" else "qwen-vl-max")),
            "endpoint": submitted.endpoint or str(saved.get("endpoint") or ("https://api.apikey.fan/v1/systemone" if name == "typesafe" else "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions")),
        }
        if submitted.api_key:
            provider["api_key"] = submitted.api_key
        elif saved.get("api_key"):
            provider["api_key"] = str(saved["api_key"])
        elif saved.get("api_key_env"):
            provider["api_key_env"] = str(saved["api_key_env"])
        else:
            provider["api_key"] = ""
        providers[name] = provider
    ai["providers"] = providers
    payload["ai"] = ai
    payload["storage"] = {**(payload.get("storage") or {}), "database": str(store.path)}
    temporary_path = path.with_name(f".{path.name}.tmp")
    temporary_path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    try:
        settings = RuntimeConfig.from_file(temporary_path)
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    stop_scheduler()
    runtime_config = settings
    runtime = create_runtime(settings)
    store = runtime.review.store
    review_service = runtime.review
    crip_adapter = runtime.crip
    query_service = AlarmQueryService(crip_adapter, store)
    scheduler().start()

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

_BATCH_FILTER_KEYS = {
    "start_date", "end_date", "camera_id", "algorithm_id", "task_id", "alert_type",
    "degree", "handle_status", "archived", "human_review",
}


def _normalize_batch_filters(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in values.items()
        if key in _BATCH_FILTER_KEYS and value not in (None, "")
    }


def _crip_filter_values(filters: dict[str, Any]) -> dict[str, Any]:
    return {
        ("camera" if key == "camera_id" else key): value
        for key, value in filters.items()
    }


def _sample_batch_candidates(filters: dict[str, Any]) -> list[AlarmRecord]:
    rows = list(_SAMPLE_ALARMS)
    for key, value in filters.items():
        if key in {"start_date", "end_date"}:
            boundary = str(value).replace("T", " ")
            if key == "start_date":
                rows = [row for row in rows if row["created_at"] >= boundary]
            else:
                rows = [row for row in rows if row["created_at"] <= boundary]
            continue
        if key == "camera_id":
            rows = [row for row in rows if row["camera"]["id"] == value]
        elif key == "algorithm_id":
            rows = [row for row in rows if row["algorithm"]["id"] == value]
        elif key == "task_id":
            rows = [row for row in rows if row["task"]["id"] == value]
        elif key == "alert_type":
            rows = [row for row in rows if row["alert_type"] == value]
        elif key == "degree":
            rows = [row for row in rows if row["platform_status"]["degree"] == int(value)]
        elif key == "handle_status":
            rows = [row for row in rows if row["platform_status"]["handle_status"] == int(value)]
        elif key == "archived":
            rows = [row for row in rows if row["platform_status"]["archived"] == int(value)]
        elif key == "human_review":
            rows = [row for row in rows if row["local_status"]["human_review"] == value]
    return [_alarm_record(row) for row in rows]


async def _load_batch_candidates(filters: dict[str, Any]) -> dict[str, Any]:
    if not runtime_config.base or not runtime_config.username or not runtime_config.password:
        records = _sample_batch_candidates(filters)
        return {
            "items": records,
            "matched_count": len(records),
            "candidate_count": len(records),
            "truncated": False,
        }
    candidates = await query_service.load_candidates(_crip_filter_values(filters))
    return {
        "items": candidates.items,
        "matched_count": candidates.total,
        "candidate_count": candidates.candidate_total,
        "truncated": candidates.truncated,
    }


@app.get("/", response_class=HTMLResponse)
async def index():
    return (ROOT / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/api/config")
async def get_config():
    active_key = runtime_config.provider_config().api_key
    provider_values = {
        name: {
            "model": config.model,
            "endpoint": config.endpoint,
            "configured": bool(config.api_key),
        }
        for name, config in runtime_config.providers.items()
    }
    return {
        "path": str(config_path()),
        "configured": bool(runtime_config.base and runtime_config.username and
                            runtime_config.password and active_key),
        "provider": runtime_config.provider,
        "positive_threshold": runtime_config.positive,
        "negative_threshold": runtime_config.negative,
        "providers": provider_values,
    }


def _configured(settings: RuntimeConfig) -> bool:
    return bool(
        settings.base and settings.username and settings.password
        and settings.provider_config().api_key
    )


@app.post("/api/config")
async def save_config(values: ConnectionConfig):
    try:
        apply_connection_config(values)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"path": str(config_path()), "configured": _configured(runtime_config)}


@app.get("/api/alarms")
async def alarms(
    start_date: str | None = Query(default=None), end_date: str | None = Query(default=None),
    camera_id: str | None = Query(default=None), algorithm_id: str | None = Query(default=None),
    task_id: str | None = Query(default=None), alert_type: str | None = Query(default=None),
    degree: int | None = Query(default=None), handle_status: int | None = Query(default=None),
    archived: int | None = Query(default=None), human_review: str | None = Query(default=None),
    current: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200),
):
    if not runtime_config.base or not runtime_config.username or not runtime_config.password:
        rows = _SAMPLE_ALARMS
        if algorithm_id:
            rows = [row for row in rows if row["algorithm"]["id"] == algorithm_id]
        if degree is not None:
            rows = [row for row in rows if row["platform_status"]["degree"] == degree]
        if archived is not None:
            rows = [row for row in rows if row["platform_status"]["archived"] == archived]
        if human_review:
            rows = [row for row in rows if row["local_status"]["human_review"] == human_review]
        start = (current - 1) * page_size
        return {"items": rows[start:start + page_size], "total": len(rows),
                "page": current, "page_size": page_size,
                "candidate_total": len(rows), "available_total": len(rows),
                "total_pages": (len(rows) + page_size - 1) // page_size,
                "has_next": start + page_size < len(rows), "truncated": False,
                "truncation_message": None}
    query = {"start_date": start_date, "end_date": end_date, "camera": camera_id,
             "algorithm_id": algorithm_id, "task_id": task_id, "alert_type": alert_type,
             "degree": degree, "handle_status": handle_status, "archived": archived,
             "human_review": human_review,
             "current": current, "page_size": page_size}
    try:
        result = await query_service.search({k: v for k, v in query.items() if v is not None})
    except (CripError, OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"CRIP_QUERY_FAILED: {type(exc).__name__}") from None
    return result


@app.get("/workbench", response_class=HTMLResponse)
async def workbench():
    return (ROOT / "static" / "workbench.html").read_text(encoding="utf-8")


@app.get("/api/review-workbench")
async def review_workbench(batch_id: str | None = Query(default=None), alarm_id: str | None = Query(default=None)):
    selected = store.get_batch(batch_id) if batch_id else store.latest_batch()
    if alarm_id and not batch_id:
        owner_batch_id = store.batch_for_alarm(alarm_id)
        if owner_batch_id:
            selected = store.get_batch(owner_batch_id)
    if alarm_id and (selected is None or alarm_id not in selected[1]):
        alarm_result = ReviewService(store).get_alarm(alarm_id)
        if alarm_result is None:
            return {"batch_id": None, "items": []}
        item = alarm_result["alarm"]
        analysis = alarm_result["analysis"]
        item["ai"] = analysis["result"] if analysis else None
        item["ai_status"] = analysis["status"] if analysis else "queued"
        item["ai_error"] = analysis["error"] if analysis else None
        item["review"] = store.get_review(alarm_id)
        item["queue_status"] = "not_queued"
        return {
            "batch_id": None,
            "batch_status": None,
            "positive_threshold": None,
            "negative_threshold": None,
            "items": [item],
        }
    if selected is None:
        return {"batch_id": None, "items": []}
    batch, alarm_ids = selected
    items = []
    for item_alarm_id in alarm_ids:
        result = ReviewService(store).get_alarm(item_alarm_id)
        if result:
            item = result["alarm"]
            analysis = result["analysis"]
            item["ai"] = analysis["result"] if analysis else None
            item["ai_status"] = analysis["status"] if analysis else "queued"
            item["ai_error"] = analysis["error"] if analysis else None
            item["review"] = store.get_review(item_alarm_id)
            item["queue_status"] = store.get_batch_item_status(batch.batch_id, item_alarm_id) or "queued"
            items.append(item)
    return {
        "batch_id": batch.batch_id,
        "batch_status": batch.status,
        "positive_threshold": batch.positive_threshold,
        "negative_threshold": batch.negative_threshold,
        "items": items,
    }


@app.get("/api/options")
async def options():
    if not runtime_config.base or not runtime_config.username or not runtime_config.password:
        return {"cameras": [{"id": "cam-1", "name": "展厅右"}, {"id": "cam-2", "name": "仓库入口"}],
                "algorithms": [{"id": "alg-1", "name": "alg-1:人员入侵识别"},
                               {"id": "alg-2", "name": "alg-2:烟火识别"}],
                "tasks": [{"id": "task-1", "name": "默认任务"}]}
    try:
        return await query_service.options()
    except (CripError, OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"CRIP_OPTIONS_FAILED: {type(exc).__name__}") from None


def _alarm_record(payload: dict) -> AlarmRecord:
    """Convert the stable client schema or a CRIP row into the domain model."""
    nested = {field_name: payload.get(field_name) for field_name in ("camera", "algorithm", "task")}
    for field_name, value in nested.items():
        if value is not None and not isinstance(value, dict):
            raise ValueError(f"{field_name} must be an object")
    camera = nested["camera"] or {}
    algorithm = nested["algorithm"] or {}
    task = nested["task"] or {}
    row = {
        **payload,
        "id": payload.get("platform_id") or payload.get("id"),
        "data_id": payload.get("data_id") or payload.get("alarm_id"),
        "camera_uuid": camera.get("id") or payload.get("camera_id"),
        "camera_name": camera.get("name") or payload.get("camera_name"),
        "algorithm_id": algorithm.get("id") or payload.get("algorithm_id"),
        "algorithm_name": algorithm.get("name") or payload.get("algorithm_name"),
        "analysis_job_id": task.get("id") or payload.get("task_id"),
        "analysis_job_name": task.get("name") or payload.get("task_name"),
        "url": payload.get("image_url") or payload.get("url"),
    }
    return AlarmRecord.from_crip(row)


@app.post("/api/batches/preview")
async def preview_batch(request: BatchPreview):
    filters = _normalize_batch_filters(request.filters)
    try:
        if not runtime_config.base or not runtime_config.username or not runtime_config.password:
            records = _sample_batch_candidates(filters)
            preview = [query_service._public_alarm(record) for record in records[:50]]
            matched_count = len(records)
            truncated = False
            candidate_count = len(records)
        else:
            result = await query_service.search({
                **_crip_filter_values(filters), "current": 1, "page_size": 50,
            })
            preview = result["items"]
            matched_count = result["total"]
            candidate_count = result["candidate_total"]
            truncated = result["truncated"]
    except (CripError, OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"CRIP_QUERY_FAILED: {type(exc).__name__}") from None
    return {
        "filters": filters,
        "matched_count": matched_count,
        "candidate_count": candidate_count,
        "preview_count": len(preview),
        "items": preview,
        "truncated": truncated,
        "truncation_message": (
            "匹配结果超过 10,000 条候选上限，仅加载前 10,000 条，请缩小筛选范围。"
            if truncated else None
        ),
    }


@app.post("/api/batches", status_code=201)
async def create_batch(request: BatchCreate):
    if not request.name.strip():
        raise HTTPException(status_code=422, detail="BATCH_NAME_REQUIRED")
    if request.filters is not None:
        filters = _normalize_batch_filters(request.filters)
        try:
            candidates = await _load_batch_candidates(filters)
        except (CripError, OSError, ValueError) as exc:
            raise HTTPException(status_code=502, detail=f"CRIP_QUERY_FAILED: {type(exc).__name__}") from None
        if candidates["truncated"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "BATCH_QUERY_TRUNCATED",
                    "message": "匹配结果超过 10,000 条候选上限，请缩小筛选范围后重试。",
                    "matched_count": candidates["matched_count"],
                    "candidate_count": candidates["candidate_count"],
                },
            )
        try:
            summary = store.create_batch_from_alarms(
                request.name,
                candidates["items"],
                filters=filters,
                matched_count=candidates["matched_count"],
                positive_threshold=runtime_config.positive,
                negative_threshold=runtime_config.negative,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        if summary["added_count"]:
            await scheduler().enqueue()
        batch = store.get_batch(summary["batch_id"])
        return {
            "batch_id": summary["batch_id"],
            "name": batch[0].name,
            "status": batch[0].status,
            "item_count": batch[0].item_count,
            "positive_threshold": batch[0].positive_threshold,
            "negative_threshold": batch[0].negative_threshold,
            "filters": filters,
            **summary,
        }
    batch_id = store.create_batch(
        request.name,
        positive_threshold=runtime_config.positive,
        negative_threshold=runtime_config.negative,
    )
    batch = store.get_batch(batch_id)
    return {
        "batch_id": batch_id,
        "name": batch[0].name,
        "status": batch[0].status,
        "item_count": 0,
        "positive_threshold": batch[0].positive_threshold,
        "negative_threshold": batch[0].negative_threshold,
    }


@app.post("/api/batches/{batch_id}/items")
async def add_batch_items(batch_id: str, request: BatchItems):
    if store.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND")
    try:
        records = []
        for item in request.alarms:
            record = _alarm_record(item)
            existing = store.get_alarm(record.alarm_id)
            if existing and not record.image_url and existing.image_url:
                merged_raw = {**existing.raw,
                              **{key: value for key, value in record.raw.items()
                                 if value not in (None, "")}}
                record = replace(record, image_url=existing.image_url,
                                 raw=merged_raw)
            records.append(record)
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        summary = store.add_to_batch_with_summary(batch_id, records)
    except KeyError:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if summary["added_count"]:
        await scheduler().enqueue()
    batch = store.get_batch(batch_id)
    return {
        "batch_id": batch_id,
        "item_count": batch[0].item_count,
        "alarm_ids": batch[1],
        "added_count": summary["added_count"],
        "excluded_count": summary["excluded_count"],
        "excluded": summary["excluded"],
    }


@app.post("/api/batches/{batch_id}/analyze")
async def analyze_batch(batch_id: str):
    if store.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND")
    await scheduler().enqueue()
    return {"batch_id": batch_id, "status": store.get_batch(batch_id)[0].status}


@app.post("/api/batches/{batch_id}/cancel")
async def cancel_batch(batch_id: str):
    if store.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND")
    store.cancel_batch(batch_id)
    await scheduler().enqueue()
    return {"batch_id": batch_id, "status": store.get_batch(batch_id)[0].status}


@app.post("/api/batches/{batch_id}/retry")
async def retry_batch(batch_id: str):
    if store.get_batch(batch_id) is None:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND")
    count = store.retry_failed_items(batch_id)
    await scheduler().enqueue()
    return {"batch_id": batch_id, "status": store.get_batch(batch_id)[0].status,
            "requeued": count}


@app.get("/api/batches/{batch_id}")
async def get_batch(batch_id: str):
    result = store.get_batch(batch_id)
    if result is None:
        raise HTTPException(status_code=404, detail="BATCH_NOT_FOUND")
    batch, item_ids = result
    return {
        "batch_id": batch.batch_id,
        "name": batch.name,
        "status": batch.status,
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
        "item_count": batch.item_count,
        "positive_threshold": batch.positive_threshold,
        "negative_threshold": batch.negative_threshold,
        "alarm_ids": item_ids,
        "items": store.get_batch_items(batch_id),
        "filters": batch.filters,
        "matched_count": batch.matched_count,
        "added_count": batch.added_count,
        "excluded_count": batch.excluded_count,
        "excluded": batch.excluded,
        "truncated": batch.truncated,
    }


@app.get("/api/alarms/{alarm_id}")
async def get_alarm(alarm_id: str):
    result = review_service.get_alarm(alarm_id)
    if result is None:
        raise HTTPException(status_code=404, detail="ALARM_NOT_FOUND")
    return result


@app.post("/api/alarms/{alarm_id}/analyze")
async def analyze_alarm(alarm_id: str, request: Request):
    blocked_headers = {name.lower() for name in request.headers} & {
        "x-review-provider", "x-typesafe-key", "x-alibaba-key",
        "x-alibaba-endpoint", "x-alibaba-model",
    }
    if blocked_headers:
        raise HTTPException(status_code=400, detail="PROVIDER_OVERRIDES_DISABLED")
    provider = runtime_config.provider
    try:
        service = review_service
        active_key = runtime_config.provider_config(provider).api_key
        if not active_key:
            if provider == "alibaba":
                raise HTTPException(status_code=400, detail="ALIBABA_KEY_REQUIRED")
            raise HTTPException(status_code=400, detail="TYPESAFE_KEY_REQUIRED")
        return await service.analyze(alarm_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="ALARM_NOT_FOUND") from None
    except ValueError:
        raise HTTPException(status_code=400, detail="INVALID_ALIBABA_CONFIG") from None
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@app.get("/api/alarms/{alarm_id}/image")
async def alarm_image(alarm_id: str):
    alarm = store.get_alarm(alarm_id)
    if alarm is None or not alarm.image_url:
        raise HTTPException(status_code=404, detail="IMAGE_NOT_FOUND")
    if crip_adapter is None:
        raise HTTPException(status_code=503, detail="CRIP_NOT_CONFIGURED")
    try:
        from fastapi.responses import Response
        return Response(await crip_adapter.image(alarm.image_url), media_type="image/jpeg")
    except CripError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/alarms/{alarm_id}/review")
async def get_review(alarm_id: str):
    review = store.get_review(alarm_id)
    if review is None:
        return {"alarm_id": alarm_id, "verdict": None, "note": "", "source": None, "sync": None}
    return {**review, "sync": store.get_review_sync(alarm_id, review["verdict"])}


@app.post("/api/alarms/{alarm_id}/review/retry")
async def retry_review_sync(alarm_id: str):
    alarm = store.get_alarm(alarm_id)
    review = store.get_review(alarm_id)
    sync = store.get_review_sync(alarm_id)
    if alarm is None or (review is None and sync is None):
        raise HTTPException(status_code=404, detail="REVIEW_NOT_FOUND")
    verdict = review["verdict"] if review else sync["verdict"]
    result = await StatusService(crip_adapter, store).sync_review(
        alarm, verdict, origin="human"
    )
    return {"alarm_id": alarm_id, "sync": result}


@app.post("/api/alarms/{alarm_id}/review")
async def save_review(alarm_id: str, request: ReviewRequest):
    if request.alarm is not None:
        record = _alarm_record(request.alarm)
        if record.alarm_id != alarm_id:
            raise HTTPException(status_code=400, detail="ALARM_ID_MISMATCH")
        store.upsert_alarm(record)
    try:
        service = ReviewService(store, status_service=StatusService(crip_adapter, store))
        return await service.save_review(alarm_id, request.verdict, request.note, request.source)
    except KeyError:
        raise HTTPException(status_code=404, detail="ALARM_NOT_FOUND") from None
