"""配置持久化：只依赖一个 JSON 文件，便于 Docker 卷挂载。"""
from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Dict

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
CONFIG_FILE = Path(os.getenv("CONFIG_FILE", str(DATA_DIR / "config.json")))
HLS_DIR = Path(os.getenv("HLS_DIR", "/app/hls"))

DATA_DIR.mkdir(parents=True, exist_ok=True)
HLS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG: Dict[str, Any] = {
    "auto_rotate": True,
    "rotate_seconds": 900,          # 默认 15 分钟轮播一次
    "quality": "OD",
    "auto_discover": False,          # 开启后自动从分区随机拉取直播
    "discover_category": "game",     # 发现分区，默认游戏
    "android_client": True,          # 伪装安卓手机客户端解析与拉流
    "schedule_enabled": False,       # 每日定时启停开关
    "schedule_start": "08:00",       # 每日开始播放时间（HH:MM）
    "schedule_stop": "23:00",        # 每日停止播放时间（HH:MM）
    "items": [],
}

_lock = threading.Lock()


def _normalize_hhmm(value: Any, default: str) -> str:
    """把时间规范化为 HH:MM（24 小时制），非法值回退默认。"""
    if not isinstance(value, str):
        return default
    s = value.strip()
    try:
        parts = s.split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}"
    except (IndexError, ValueError, AttributeError):
        pass
    return default


def _normalize(raw: Dict[str, Any] | None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(raw, dict):
        for key in DEFAULT_CONFIG:
            if key in raw:
                cfg[key] = raw[key]
    cfg["auto_rotate"] = bool(cfg["auto_rotate"])
    try:
        cfg["rotate_seconds"] = max(10, int(cfg["rotate_seconds"]))
    except (TypeError, ValueError):
        cfg["rotate_seconds"] = 900
    cfg["quality"] = str(cfg["quality"]).upper()
    cfg["auto_discover"] = bool(cfg.get("auto_discover", False))
    cfg["discover_category"] = str(cfg.get("discover_category") or "game").lower()
    cfg["android_client"] = bool(cfg.get("android_client", True))
    cfg["schedule_enabled"] = bool(cfg.get("schedule_enabled", False))
    cfg["schedule_start"] = _normalize_hhmm(cfg.get("schedule_start"), "08:00")
    cfg["schedule_stop"] = _normalize_hhmm(cfg.get("schedule_stop"), "23:00")
    items = []
    for it in cfg.get("items") or []:
        if not isinstance(it, dict):
            continue
        inp = str(it.get("input") or "").strip()
        if not inp:
            continue
        items.append(
            {
                "id": str(it.get("id") or uuid.uuid4()),
                "name": str(it.get("name") or ""),
                "input": inp,
            }
        )
    cfg["items"] = items
    return cfg


def load_config() -> Dict[str, Any]:
    if not CONFIG_FILE.exists():
        return _normalize(None)
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        return _normalize(None)
    return _normalize(raw)


def save_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    normalized = _normalize(cfg)
    with _lock:
        tmp = CONFIG_FILE.with_suffix(CONFIG_FILE.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(normalized, f, ensure_ascii=False, indent=2)
        tmp.replace(CONFIG_FILE)
    return normalized
