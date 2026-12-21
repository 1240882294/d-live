"""API 请求/响应模型。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ItemCreate(BaseModel):
    input: str = Field(..., description="抖音分享链接 / 直播间链接 / .m3u8 .flv 直链")
    name: Optional[str] = Field(default="", description="自定义显示名称")


class ItemUpdate(BaseModel):
    name: Optional[str] = None
    input: Optional[str] = None


class SettingsUpdate(BaseModel):
    auto_rotate: Optional[bool] = None
    rotate_seconds: Optional[int] = None
    quality: Optional[str] = None
    auto_discover: Optional[bool] = None
    discover_category: Optional[str] = None
    android_client: Optional[bool] = None
    schedule_enabled: Optional[bool] = None
    schedule_start: Optional[str] = None
    schedule_stop: Optional[str] = None


class ItemView(BaseModel):
    id: str
    name: str
    input: str
    kind: str


class CurrentView(BaseModel):
    id: str
    name: str
    input: str
    kind: str
    room_id: str = ""
    anchor_name: str = ""
    title: str = ""
    quality: str = ""
    hls_url: str = ""
    stream_host: str = ""
    started_at: float = 0.0
    elapsed: float = 0.0
    remaining: float = 0.0
    error: str = ""


class StatusView(BaseModel):
    running: bool
    auto_rotate: bool
    rotate_seconds: int
    quality: str
    auto_discover: bool = False
    discover_category: str = "game"
    android_client: bool = True
    schedule_enabled: bool = False
    schedule_start: str = "08:00"
    schedule_stop: str = "23:00"
    in_schedule_window: bool = True
    schedule_next_change: str = ""
    schedule_next_action: str = ""
    current: Optional[CurrentView] = None
    items: List[ItemView] = []
    message: str = ""
    last_error: str = ""
    ffmpeg_alive: bool = False
