import csv
import io
import json
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import alibaba
import typesafe
from config import Config
from crip import Crip, UpstreamError, alarm_key
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from models import Review, Search
from store import Store
from typesafe import alarm_description

config = Config()
store = Store(config.database)
app = FastAPI(title="Alarm Review")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
client = httpx.AsyncClient(timeout=30)
crip = Crip(config, client)
# The image endpoint exposes only the latest search results.
latest_image_keys = frozenset()


@contextmanager
def snapshot_db():
    with closing(store.connect()) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS alarm_snapshots (
                key TEXT PRIMARY KEY, alarm_json TEXT NOT NULL
            )
        """)
        yield db


def save_snapshots(items):
    with snapshot_db() as db, db:
        db.executemany(
            """
            INSERT INTO alarm_snapshots (key, alarm_json) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET alarm_json=excluded.alarm_json
            """,
            ((key, json.dumps(row, ensure_ascii=False)) for key, row in items),
        )


def alarm_snapshot(key):
    with snapshot_db() as db:
        entry = db.execute(
            "SELECT alarm_json FROM alarm_snapshots WHERE key = ?", (key,)
        ).fetchone()
    if entry is None:
        raise HTTPException(404, "ALARM_NOT_CACHED")
    return json.loads(entry["alarm_json"])


def saved_results():
    results = {}
    # Older Web versions stored reviews under id or alert_id.
    for row in store.rows():
        ident = alarm_key(json.loads(row["alarm_json"])) if row["alarm_json"] else None
        key = str(ident) if ident is not None else row["key"]
        saved = results.setdefault(key, {})
        for name, result in (("review", store.review_of(row)), ("ai", store.ai_of(row))):
            if result is not None and (key == row["key"] or name not in saved):
                if name == "review":
                    result["key"] = key
                saved[name] = result
    return results


def fail(e):
    raise HTTPException(502, {"error": str(e)})


@app.get("/", response_class=HTMLResponse)
async def root():
    return (Path(__file__).parent / "static" / "index.html").read_text()


@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "platform_configured": config.crip_configured,
        "typesafe_configured": bool(config.typesafe_key),
        "provider": config.provider,
        "alibaba_configured": bool(config.alibaba_key),
        "alibaba_endpoint": config.alibaba_endpoint,
        "alibaba_model": config.alibaba_model,
    }


def camera_items(cams):
    out = []
    for c in cams:
        name = c.get("camera_name") or c.get("name") or c.get("camera_uuid") or c.get("camera_id")
        ident = c.get("camera_uuid") or c.get("uuid") or c.get("camera_id") or c.get("id") or name
        if ident:
            out.append({"id": str(ident), "name": str(name or ident)})
    return out


def derived(rows, keys):
    names = set()
    for r in rows:
        for k in keys:
            v = r.get(k)
            for x in v if isinstance(v, list) else [v]:
                if isinstance(x, dict):
                    x = x.get("name") or x.get("id")
                if x:
                    names.add(str(x))
    return [{"id": n, "name": n} for n in sorted(names)]


@app.get("/api/options")
async def options():
    try:
        rows = await crip.search(Search(limit=100))
        cams = camera_items(await crip.cameras())
        try:
            algos = await crip.algorithms()
        except UpstreamError:
            algos = []
        try:
            tasks = await crip.tasks()
        except UpstreamError:
            tasks = []
        # Fallback: derive from recent logs when the platform list is empty/unavailable.
        algos = algos or derived(rows, ["algorithms"])
        tasks = tasks or derived(rows, ["analysis_job_name"])
        return {
            "cameras": cams,
            "algorithms": algos,
            "tasks": tasks,
        }
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/search")
async def search(q: Search):
    global latest_image_keys
    try:
        rows, total = await crip.search_total(q)
    except UpstreamError as e:
        fail(e)
    out = []
    snapshots = [(str(ident), row) for row in rows if (ident := alarm_key(row)) is not None]
    save_snapshots(snapshots)
    state = saved_results()
    for key, row in snapshots:
        item = dict(row)
        item["key"] = key
        saved = state.get(key) or {}
        item["review"] = saved.get("review")
        item["ai"] = saved.get("ai")
        out.append(item)
    latest_image_keys = frozenset(key for key, _ in snapshots)
    return {"items": out, "total": total}


@app.get("/api/alarms/{key}/image")
async def image(key):
    if key not in latest_image_keys:
        raise HTTPException(404, "ALARM_NOT_CACHED")
    row = alarm_snapshot(key)
    try:
        return Response(await crip.image(row.get("url", "")), media_type="image/jpeg")
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/{key}/analyze")
async def ai(key, request: Request):
    provider = request.headers.get("X-Review-Provider") or config.provider
    if provider not in {"typesafe", "alibaba"}:
        raise HTTPException(400, "INVALID_REVIEW_PROVIDER")
    adapter = alibaba if provider == "alibaba" else typesafe
    header_name = "X-Alibaba-Key" if provider == "alibaba" else "X-TypeSafe-Key"
    api_key = request.headers.get(header_name)
    api_key = api_key or (config.alibaba_key if provider == "alibaba" else config.typesafe_key)
    if not api_key:
        return JSONResponse({"error": f"{provider.upper()}_KEY_REQUIRED"}, status_code=400)
    row = alarm_snapshot(key)
    try:
        active_config = config
        if provider == "alibaba":
            active_config = replace(
                config,
                provider="alibaba",
                alibaba_endpoint=request.headers.get("X-Alibaba-Endpoint")
                or config.alibaba_endpoint,
                alibaba_model=request.headers.get("X-Alibaba-Model") or config.alibaba_model,
            )
        result = await adapter.analyze(
            client,
            active_config,
            api_key,
            await crip.image(row.get("url", "")),
            alarm_description(row),
        )
        return store.save_ai(key, result, row)
    except (ValueError, httpx.InvalidURL):
        raise HTTPException(400, "INVALID_ALIBABA_CONFIG") from None
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/{key}/review")
async def review(key, review: Review):
    return store.save(key, review, alarm_snapshot(key))


@app.get("/api/reviews")
async def reviews():
    return store.list()


@app.get("/api/export.csv")
async def export():
    out = io.StringIO()
    rows = store.export_rows()
    fields = list(rows[0]) if rows else ["key", "verdict", "note", "updated_at"]
    w = csv.DictWriter(out, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
    return Response(
        "\ufeff" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="alarm-review.csv"'},
    )
