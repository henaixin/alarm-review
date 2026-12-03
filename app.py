import csv
import io
from pathlib import Path

import httpx
from config import Config
from crip import Crip, UpstreamError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from models import Review, Search
from store import Store
from typesafe import alarm_description, analyze

config = Config()
store = Store(config.database)
app = FastAPI(title="Alarm Review")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
client = httpx.AsyncClient(timeout=30)
crip = Crip(config, client)
cache = {}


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
            "types": sorted({str(r["alert_type"]) for r in rows if r.get("alert_type")}),
        }
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/search")
async def search(q: Search):
    try:
        rows, total = await crip.search_total(q)
    except UpstreamError as e:
        fail(e)
    out = []
    state = store.state()
    next_cache = {}
    for r in rows:
        key = str(r.get("id") or r["alert_id"])
        next_cache[key] = r
        item = dict(r)
        item["key"] = key
        saved = state.get(key) or {}
        item["review"] = saved.get("review")
        item["ai"] = saved.get("ai")
        out.append(item)
    cache.clear()
    cache.update(next_cache)
    return {"items": out, "total": total}


@app.get("/api/alarms/{key}/image")
async def image(key):
    row = cache.get(key)
    if not row:
        raise HTTPException(404, "ALARM_NOT_CACHED")
    try:
        return Response(await crip.image(row.get("url", "")), media_type="image/jpeg")
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/{key}/analyze")
async def ai(key, request: Request):
    api_key = request.headers.get("X-TypeSafe-Key") or config.typesafe_key
    if not api_key:
        return JSONResponse({"error": "TYPESAFE_KEY_REQUIRED"}, status_code=400)
    row = cache.get(key)
    if not row:
        raise HTTPException(404, "ALARM_NOT_CACHED")
    try:
        result = await analyze(
            client, config, api_key, await crip.image(row.get("url", "")), alarm_description(row)
        )
        return store.save_ai(key, result, row)
    except UpstreamError as e:
        fail(e)


@app.post("/api/alarms/{key}/review")
async def review(key, review: Review):
    if key not in cache:
        raise HTTPException(404, "ALARM_NOT_CACHED")
    return store.save(key, review, cache[key])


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
