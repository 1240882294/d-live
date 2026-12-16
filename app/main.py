"""FastAPI 入口：Web 监控界面 + 控制 API + HLS 静态分发。"""
from __future__ import annotations

import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import HLS_DIR
from .logbuf import logbuf
from .models import ItemCreate, ItemView, SettingsUpdate, StatusView
from .supervisor import StreamSupervisor

STATIC_DIR = Path(__file__).resolve().parent / "static"

mimetypes.add_type("application/vnd.apple.mpegurl", ".m3u8")
mimetypes.add_type("video/mp2t", ".ts")


@asynccontextmanager
async def lifespan(app: FastAPI):
    supervisor = StreamSupervisor()
    await supervisor.start()
    app.state.supervisor = supervisor
    yield
    await supervisor.stop()


app = FastAPI(title="抖音直播轮播盒", lifespan=lifespan)


def sup(request: Request) -> StreamSupervisor:
    return request.app.state.supervisor


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/hls", StaticFiles(directory=HLS_DIR), name="hls")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/api/logs")
async def get_logs(after: int = 0, limit: int = 120):
    """拉取内存日志（不落盘、自动淘汰）。after 用于增量拉取。"""
    return {"logs": logbuf.tail(limit=min(max(limit, 1), 200), after_seq=after)}


@app.post("/api/logs/clear")
async def clear_logs():
    logbuf.clear()
    return {"ok": True}


@app.get("/api/status", response_model=StatusView)
async def get_status(request: Request):
    return sup(request).status()


@app.post("/api/items", response_model=ItemView)
async def add_item(request: Request, payload: ItemCreate):
    if not payload.input.strip():
        raise HTTPException(status_code=400, detail="链接不能为空")
    item = await sup(request).add_item(payload.input, payload.name or "")
    return {
        "id": item["id"],
        "name": item["name"],
        "input": item["input"],
        "kind": "hls" if ".m3u8" in item["input"].lower() else "page",
    }


@app.delete("/api/items/{item_id}")
async def delete_item(request: Request, item_id: str):
    if not await sup(request).delete_item(item_id):
        raise HTTPException(status_code=404, detail="条目不存在")
    return {"ok": True}


@app.put("/api/settings")
async def update_settings(request: Request, payload: SettingsUpdate):
    await sup(request).update_settings(payload.model_dump(exclude_none=True))
    return sup(request).status()


@app.post("/api/control/next")
async def control_next(request: Request):
    await sup(request).next()
    return {"ok": True}


@app.post("/api/control/previous")
async def control_previous(request: Request):
    await sup(request).previous()
    return {"ok": True}


@app.post("/api/control/play")
async def control_play(request: Request):
    await sup(request).play()
    return {"ok": True}


@app.post("/api/control/pause")
async def control_pause(request: Request):
    await sup(request).pause()
    return {"ok": True}


@app.post("/api/control/shuffle")
async def control_shuffle(request: Request):
    """立即随机换一个直播（自动发现模式）。"""
    await sup(request).refresh_random()
    return {"ok": True}


@app.post("/api/items/{item_id}/play")
async def control_play_item(request: Request, item_id: str):
    if not await sup(request).switch_to(item_id):
        raise HTTPException(status_code=404, detail="条目不存在")
    return {"ok": True}
