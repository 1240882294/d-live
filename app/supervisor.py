"""后台播放守护：解析 → ffmpeg 拉取 → HLS 切片 → 自动轮播。

关键设计：播放循环运行在 FastAPI 进程内，与任何浏览器连接无关；
关闭网页、关闭标签、断开 WebSocket 都不会影响后台拉流。
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import signal
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

from .config import DATA_DIR, HLS_DIR, load_config, save_config
from .discovery import pick_random_room
from .resolver import StreamInfo, guess_kind, resolve_stream


class StreamSupervisor:
    def __init__(self) -> None:
        self.cfg: Dict[str, Any] = load_config()
        self.items: list[dict] = deepcopy(self.cfg["items"])
        self.current_idx: int = -1
        self.current_item: Optional[dict] = None
        self.stream_info: StreamInfo = StreamInfo()
        self.started_at: float = 0.0
        self.proc: Optional[subprocess.Popen] = None
        self.log_handle = None
        self.playback_enabled: bool = True
        self.message: str = "就绪"
        self._force_switch: bool = False
        self._retry_after: float = 0.0
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None
        self._recent_rids: set = set()   # 自动发现时避免短期内重复同一直播间
        self._discover_failed: bool = False

    # ---------- 生命周期 ----------
    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="stream-supervisor")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._kill_ffmpeg()

    # ---------- 主循环 ----------
    async def _loop(self) -> None:
        while True:
            try:
                target: Optional[dict] = None
                async with self._lock:
                    auto_discover = bool(self.cfg.get("auto_discover"))
                    rotate_due = (
                        self.cfg["auto_rotate"]
                        and self.current_item is not None
                        and self.started_at > 0
                        and time.time() - self.started_at >= self.cfg["rotate_seconds"]
                    )
                    proc_dead = self.proc is not None and self.proc.poll() is not None
                    retry_waiting = time.time() < self._retry_after
                    if proc_dead and time.time() - self.started_at < 5:
                        self._retry_after = time.time() + 15
                        self.message = "拉流失败，15 秒后重试"

                    if auto_discover:
                        # 自动发现模式：到点/失败/手动切换时，拉一个随机游戏直播
                        need_new = (
                            self._force_switch
                            or rotate_due
                            or proc_dead
                            or self.current_item is None
                        )
                        if (
                            need_new
                            and self.playback_enabled
                            and not retry_waiting
                        ):
                            target = {"__discover__": True}
                            self._force_switch = False
                    else:
                        # 手动列表模式（原逻辑）
                        if not self.items:
                            if self.current_item is not None:
                                self.current_item = None
                                self.stream_info = StreamInfo()
                                self.started_at = 0.0
                                self.message = "播放列表为空"
                            if self.proc:
                                asyncio.create_task(self._kill_ffmpeg())
                        else:
                            if self.current_idx < 0 or self.current_idx >= len(self.items):
                                self.current_idx = 0
                                self._force_switch = True
                            if (
                                (self._force_switch or rotate_due or proc_dead)
                                and self.playback_enabled
                                and not retry_waiting
                            ):
                                if rotate_due and not self._force_switch:
                                    self.current_idx = (self.current_idx + 1) % len(self.items)
                                target = deepcopy(self.items[self.current_idx])
                                self._force_switch = False

                if target is not None:
                    if target.get("__discover__"):
                        await self._switch_random()
                    else:
                        await self._switch(target)

            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001 - 守护循环不能因单次异常退出
                self.message = f"调度异常：{exc}"
            await asyncio.sleep(1)

    async def _switch_random(self) -> None:
        """自动发现：拉分区随机直播间，构造条目后走统一的 _switch。"""
        async with self._lock:
            category = self.cfg.get("discover_category", "game")
            cookies = os.getenv("DOUYIN_COOKIES", "")
            proxy = os.getenv("DOUYIN_PROXY") or None
            recent = set(self._recent_rids)

        room = await pick_random_room(category, cookies, proxy, exclude_rids=recent)
        if room is None:
            async with self._lock:
                self.message = "随机发现直播失败，15 秒后重试"
                self._retry_after = time.time() + 15
                self.started_at = 0.0
                self.current_item = None
            return

        # 维护最近直播间集合（只保留最近 8 个，避免长期重复）
        async with self._lock:
            self._recent_rids.add(room.web_rid)
            if len(self._recent_rids) > 8:
                self._recent_rids = set(list(self._recent_rids)[-8:])

        target = {
            "id": f"discovered-{room.web_rid}",
            "name": room.display_name,
            "input": room.url,
        }
        await self._switch(target)

    # ---------- 切换与播放 ----------
    async def _switch(self, target: dict) -> None:
        await self._kill_ffmpeg()
        async with self._lock:
            self.current_item = deepcopy(target)
            self.stream_info = StreamInfo(error="正在解析直播地址…")
            self.started_at = time.time()
            self.message = "解析中"

        info = await resolve_stream(
            target.get("input", ""),
            self.cfg.get("quality", "OD"),
            target.get("name", ""),
        )

        async with self._lock:
            # 用户可能在解析期间删掉了这个条目；自动发现的临时条目不受此限制
            is_discovered = str(target.get("id", "")).startswith("discovered-")
            if not is_discovered and not any(it.get("id") == target.get("id") for it in self.items):
                return
            # 若用户在解析期间关闭了自动发现，放弃这次发现结果
            if is_discovered and not self.cfg.get("auto_discover"):
                return
            self.stream_info = info
            self.started_at = time.time()
            if not info.is_live or not info.url:
                self.message = info.error or "直播不可用"
                self._retry_after = time.time() + 15
                if self.cfg.get("auto_rotate"):
                    self.current_idx = (self.current_idx + 1) % max(1, len(self.items))
                    self._force_switch = True
                return
            self.message = "播放中"
            self._spawn_ffmpeg_locked(info, target)

    def _spawn_ffmpeg_locked(self, info: StreamInfo, item: dict) -> None:
        key = re.sub(r"[^A-Za-z0-9_-]", "_", item.get("id", "room"))[:64]
        room_dir = HLS_DIR / key
        if room_dir.exists():
            shutil.rmtree(room_dir, ignore_errors=True)
        room_dir.mkdir(parents=True, exist_ok=True)

        headers = (
            "Referer: https://live.douyin.com/\r\n"
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36\r\n"
        )
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "warning",
            "-nostdin",
            "-rw_timeout", "15000000",
            "-headers", headers,
            "-i", info.url,
            "-c", "copy",
            "-f", "hls",
            "-hls_time", "2",
            "-hls_list_size", "6",
            "-hls_flags", "delete_segments+program_date_time",
            "-hls_segment_filename", str(room_dir / "seg_%06d.ts"),
            str(room_dir / "index.m3u8"),
        ]
        try:
            self.log_handle = (DATA_DIR / "ffmpeg.log").open("a", buffering=1)
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=self.log_handle,
                start_new_session=True,
            )
        except FileNotFoundError:
            self.message = "未找到 ffmpeg，请检查镜像"
            self.stream_info.error = "未找到 ffmpeg"

    async def _kill_ffmpeg(self) -> None:
        proc, handle = self.proc, self.log_handle
        self.proc, self.log_handle = None, None
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                await asyncio.wait_for(asyncio.to_thread(proc.wait), timeout=5)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass

    # ---------- 配置操作 ----------
    def _persist_locked(self) -> None:
        self.cfg["items"] = deepcopy(self.items)
        self.cfg = save_config(self.cfg)
        self.items = deepcopy(self.cfg["items"])

    async def add_item(self, raw_input: str, name: str = "") -> dict:
        item = {
            "id": str(int(time.time() * 1000)) + str(os.getpid() % 1000),
            "name": (name or "").strip(),
            "input": (raw_input or "").strip(),
        }
        async with self._lock:
            self.items.append(item)
            if len(self.items) == 1:
                self.current_idx = 0
                self._force_switch = True
                self.playback_enabled = True
            self._persist_locked()
        return item

    async def delete_item(self, item_id: str) -> bool:
        async with self._lock:
            before = len(self.items)
            self.items = [it for it in self.items if it.get("id") != item_id]
            if len(self.items) == before:
                return False
            if self.current_idx >= len(self.items):
                self.current_idx = 0 if self.items else -1
            if self.current_item and self.current_item.get("id") == item_id:
                self.current_item = None
                self._force_switch = True
            self._persist_locked()
            return True

    async def update_settings(self, patch: dict) -> None:
        switch_category = False
        async with self._lock:
            prev_discover = bool(self.cfg.get("auto_discover"))
            prev_category = self.cfg.get("discover_category")
            for key in (
                "auto_rotate", "rotate_seconds", "quality",
                "auto_discover", "discover_category",
            ):
                if key in patch and patch[key] is not None:
                    self.cfg[key] = patch[key]
            self.cfg = save_config(self.cfg)

            now_discover = bool(self.cfg.get("auto_discover"))
            # 切换模式（手动 <-> 自动）或切换分区时，立即切换到新目标
            if now_discover != prev_discover or (
                now_discover and self.cfg.get("discover_category") != prev_category
            ):
                switch_category = True
                self._force_switch = True
                self._retry_after = 0.0
                self.current_item = None
                self.started_at = 0.0
            if self.cfg["auto_rotate"] and self.current_item and self.started_at:
                if time.time() - self.started_at >= self.cfg["rotate_seconds"]:
                    self._force_switch = True
        if switch_category:
            await self._kill_ffmpeg()

    async def refresh_random(self) -> None:
        """立即换一个随机直播（自动发现模式下有效）。"""
        async with self._lock:
            self.cfg["auto_discover"] = True
            self.cfg = save_config(self.cfg)
            self._force_switch = True
            self._retry_after = 0.0
            self.current_item = None
            self.started_at = 0.0
        await self._kill_ffmpeg()

    async def switch_to(self, item_id: str) -> bool:
        async with self._lock:
            for idx, it in enumerate(self.items):
                if it.get("id") == item_id:
                    self.current_idx = idx
                    self._force_switch = True
                    self.playback_enabled = True
                    return True
        return False

    async def next(self) -> None:
        async with self._lock:
            if not self.items:
                return
            self.current_idx = (self.current_idx + 1) % len(self.items)
            self._force_switch = True
            self.playback_enabled = True

    async def previous(self) -> None:
        async with self._lock:
            if not self.items:
                return
            self.current_idx = (self.current_idx - 1) % len(self.items)
            self._force_switch = True
            self.playback_enabled = True

    async def pause(self) -> None:
        async with self._lock:
            self.playback_enabled = False
            self.message = "已停止"
        await self._kill_ffmpeg()

    async def play(self) -> None:
        async with self._lock:
            self.playback_enabled = True
            self._force_switch = True
            self._retry_after = 0.0
            if not self.items and not self.cfg.get("auto_discover"):
                self.message = "播放列表为空"

    # ---------- 状态输出 ----------
    def status(self) -> dict:
        now = time.time()
        current = None
        if self.current_item is not None:
            info = self.stream_info
            item = self.current_item
            key = re.sub(r"[^A-Za-z0-9_-]", "_", item.get("id", "room"))[:64]
            elapsed = max(0.0, now - self.started_at) if self.started_at else 0.0
            remaining = (
                max(0.0, self.cfg["rotate_seconds"] - elapsed)
                if self.cfg["auto_rotate"] else 0.0
            )
            current = {
                "id": item.get("id", ""),
                "name": item.get("name", ""),
                "input": item.get("input", ""),
                "kind": guess_kind(item.get("input", "")),
                "anchor_name": info.anchor_name,
                "title": info.title,
                "quality": info.quality,
                "hls_url": f"/hls/{key}/index.m3u8",
                "stream_host": info.stream_host,
                "started_at": self.started_at,
                "elapsed": round(elapsed, 1),
                "remaining": round(remaining, 1),
                "error": info.error,
            }
        alive = self.proc is not None and self.proc.poll() is None
        return {
            "running": bool(self.playback_enabled and alive),
            "ffmpeg_alive": alive,
            "auto_rotate": self.cfg["auto_rotate"],
            "rotate_seconds": self.cfg["rotate_seconds"],
            "quality": self.cfg["quality"],
            "auto_discover": bool(self.cfg.get("auto_discover")),
            "discover_category": self.cfg.get("discover_category", "game"),
            "current": current,
            "items": [
                {
                    "id": it.get("id", ""),
                    "name": it.get("name", ""),
                    "input": it.get("input", ""),
                    "kind": guess_kind(it.get("input", "")),
                }
                for it in self.items
            ],
            "message": self.message,
        }
