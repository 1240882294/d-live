"""内存环形日志缓冲。

设计目标：
- 日志只存在内存中（deque 定长），旧的自动淘汰，不落盘、不显示大小。
- 关键日志同时写到 stdout/stderr，容器日志页（Docker / NAS）可实时查看。
- 供 Web 界面通过 /api/logs 拉取展示。

线程安全：deque 自带线程安全的 append/pop；读取时做一次快照。
"""
from __future__ import annotations

import sys
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional

# 只保留最近 N 条，超出自动丢弃最早的
MAX_LINES = 200


class LogBuffer:
    def __init__(self, maxlen: int = MAX_LINES) -> None:
        self._buf: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0

    def add(self, level: str, message: str, source: str = "app") -> None:
        self._seq += 1
        ts = time.strftime("%H:%M:%S", time.localtime())
        entry: Dict[str, Any] = {
            "seq": self._seq,
            "time": ts,
            "level": str(level).upper(),
            "source": source,
            "message": str(message),
        }
        with self._lock:
            self._buf.append(entry)
        # 同步到标准输出，容器日志页可见；ffmpeg 原始日志走 stdout 即可
        target = sys.stderr if entry["level"] in ("ERROR", "WARN") else sys.stdout
        try:
            target.write(f"[{ts}] [{entry['level']}] {message}\n")
            target.flush()
        except Exception:  # noqa: BLE001 - 日志写入失败不能影响主流程
            pass

    def tail(self, limit: int = 120, after_seq: int = 0) -> List[Dict[str, Any]]:
        """返回最新 limit 条；after_seq>0 时只返回序号更大的（增量拉取）。"""
        with self._lock:
            items = list(self._buf)
        if after_seq > 0:
            items = [e for e in items if e.get("seq", 0) > after_seq]
        return items[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


logbuf = LogBuffer()


def log(level: str, message: str, source: str = "app") -> None:
    logbuf.add(level, message, source)


def last_error(after_seq: int = 0, limit: int = 20) -> Optional[str]:
    """取最近的 ERROR/WARN 日志文本，用于给前端展示失败原因。"""
    with logbuf._lock:
        items = list(logbuf._buf)
    hits = [
        e for e in items
        if e.get("seq", 0) > after_seq and e.get("level") in ("ERROR", "WARN")
    ]
    if not hits:
        return None
    return " | ".join(e["message"] for e in hits[-limit:])
