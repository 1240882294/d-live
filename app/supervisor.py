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
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

from .config import HLS_DIR, load_config, save_config
from .discovery import pick_random_room
from .logbuf import log
from .resolver import StreamInfo, ffmpeg_headers, guess_kind, resolve_stream


class StreamSupervisor:
    def __init__(self) -> None:
        self.cfg: Dict[str, Any] = load_config()
        self.items: list[dict] = deepcopy(self.cfg["items"])
        self.current_idx: int = -1
        self.current_item: Optional[dict] = None
        self.stream_info: StreamInfo = StreamInfo()
        self.started_at: float = 0.0
        self.proc: Optional[subprocess.Popen] = None
        self.playback_enabled: bool = True
        self.message: str = "就绪"
        self.last_error: str = ""            # 最近一次拉取失败的可见原因
        self.error_seq: int = 0              # 记录错误日志游标，用于取 ffmpeg 原因
        self._force_switch: bool = False
        self._retry_after: float = 0.0
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None
        self._recent_rids: set = set()   # 自动发现时避免短期内重复同一直播间
        self._log_thread: Optional[threading.Thread] = None
        self._schedule_in_window: bool = self._in_schedule_window()  # 当前是否处于每日播放时段
        self._schedule_dirty: bool = False

    # ---------- 每日定时窗口 ----------
    @staticmethod
    def _now_hhmm() -> str:
        """按容器本地时区（默认 Asia/Shanghai）返回当前 HH:MM。"""
        return time.strftime("%H:%M", time.localtime())

    def _in_schedule_window(self, at_hhmm: Optional[str] = None) -> bool:
        """判断给定时刻是否处于每日播放时段；支持跨天区间。"""
        if not self.cfg.get("schedule_enabled"):
            return True
        now = at_hhmm or self._now_hhmm()
        start = self.cfg.get("schedule_start", "08:00")
        stop = self.cfg.get("schedule_stop", "23:00")
        if start == stop:
            return True  # 起止相同视为全天播放
        if start < stop:
            return start <= now < stop
        # 跨天：例如 22:00 → 02:00
        return now >= start or now < stop

    def _next_schedule_info(self) -> dict:
        """返回下次计划任务切换的时间与动作，供前端展示。"""
        if not self.cfg.get("schedule_enabled"):
            return {"enabled": False, "in_window": True, "next_change": "", "next_action": ""}
        now = self._now_hhmm()
        in_window = self._in_schedule_window(now)
        start = self.cfg.get("schedule_start", "08:00")
        stop = self.cfg.get("schedule_stop", "23:00")
        # 从当前分钟往后找下一个边界（最多 48 小时）
        base = time.localtime()
        for delta in range(0, 48 * 60 + 1):
            t = time.localtime(time.mktime(base) + delta * 60)
            hhmm = time.strftime("%H:%M", t)
            was_in = self._in_schedule_window(
                time.strftime("%H:%M", time.localtime(time.mktime(base) + (delta - 1) * 60))
            ) if delta > 0 else in_window
            now_in = self._in_schedule_window(hhmm)
            if now_in != was_in:
                return {
                    "enabled": True,
                    "in_window": in_window,
                    "next_change": hhmm,
                    "next_action": "start" if now_in else "stop",
                }
        return {"enabled": True, "in_window": in_window, "next_change": "", "next_action": ""}

    async def _apply_schedule(self) -> None:
        """每分钟检查一次计划任务窗口变化，到点自动启停后台拉流。"""
        in_window = self._in_schedule_window()
        async with self._lock:
            window_changed = in_window != self._schedule_in_window
            changed = window_changed or self._schedule_dirty
            self._schedule_in_window = in_window
            self._schedule_dirty = False
            if not changed:
                return
            if not in_window:
                # 进入关闭时段：停止拉流
                self.current_item = None
                self.stream_info = StreamInfo()
                self.started_at = 0.0
                self.last_error = ""
                self.message = f"计划任务：{self.cfg.get('schedule_stop')} 已到关闭时间"
                need_kill = True
                action = "stop"
            else:
                # 进入播放时段：恢复拉流
                self._force_switch = True
                self._retry_after = 0.0
                self.message = "计划任务：已到开启时间，开始拉流"
                need_kill = False
                action = "start"
        if need_kill:
            await self._kill_ffmpeg()
        if window_changed:
            log("INFO", f"计划任务触发：{'开始播放' if action == 'start' else '停止播放'}（时段 {self.cfg.get('schedule_start')}–{self.cfg.get('schedule_stop')}）")

    # ---------- 生命周期 ----------
    async def start(self) -> None:
        self._schedule_in_window = self._in_schedule_window()
        mode = "自动发现" if self.cfg.get("auto_discover") else "手动列表"
        sched = (
            f"，计划任务={'开' if self.cfg.get('schedule_enabled') else '关'}"
            f"（{self.cfg.get('schedule_start')}–{self.cfg.get('schedule_stop')}）"
        )
        client = "安卓客户端" if self.cfg.get("android_client", True) else "PC 客户端"
        log("INFO", f"守护进程启动，模式={mode}，轮播间隔={self.cfg['rotate_seconds']}秒，画质={self.cfg['quality']}，{client}{sched}")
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
                await self._apply_schedule()
                target: Optional[dict] = None
                async with self._lock:
                    play_allowed = self.playback_enabled and self._schedule_in_window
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
                        reason = self._collect_recent_error()
                        self.last_error = reason or "ffmpeg 拉流进程异常退出"
                        log("WARN", f"拉流中断：{self.last_error}（15 秒后重试）")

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
                            and play_allowed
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
                                and play_allowed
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
                log("ERROR", f"调度异常：{exc}")
            await asyncio.sleep(1)

    async def _switch_random(self) -> None:
        """自动发现：拉分区随机直播间，构造条目后走统一的 _switch。"""
        async with self._lock:
            category = self.cfg.get("discover_category", "game")
            cookies = os.getenv("DOUYIN_COOKIES", "")
            proxy = os.getenv("DOUYIN_PROXY") or None
            recent = set(self._recent_rids)

        log("INFO", f"正在从「{category}」分区随机发现直播…")
        room = await pick_random_room(category, cookies, proxy, exclude_rids=recent)
        if room is None:
            reason = "未获取到分区直播列表（可能是网络、代理或 Cookie 问题，或该分区暂无直播）"
            async with self._lock:
                self.message = "随机发现直播失败，15 秒后重试"
                self.last_error = reason
                self._retry_after = time.time() + 15
                self.started_at = 0.0
                self.current_item = None
            log("WARN", f"随机发现失败：{reason}")
            return
        log("INFO", f"发现直播间 {room.web_rid}｜{room.display_name}")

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
            from .logbuf import logbuf
            self.error_seq = logbuf._seq  # 记录本次切换时的日志位置

        label = target.get("name") or target.get("input", "")
        log("INFO", f"开始解析：{label}")
        info = await resolve_stream(
            target.get("input", ""),
            self.cfg.get("quality", "OD"),
            target.get("name", ""),
            android_client=bool(self.cfg.get("android_client", True)),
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
                raw_err = info.error or "直播不可用"
                # 避免“解析失败：解析失败：…”重复前缀
                self.last_error = raw_err if raw_err.startswith("解析失败") else f"解析失败：{raw_err}"
                self._retry_after = time.time() + 15
                log("WARN", self.last_error)
                if self.cfg.get("auto_discover"):
                    # 自动发现模式：立即换下一个随机直播
                    self._force_switch = True
                elif self.cfg.get("auto_rotate"):
                    self.current_idx = (self.current_idx + 1) % max(1, len(self.items))
                    self._force_switch = True
                return
            self.message = "播放中"
            self.last_error = ""
            log("INFO", f"解析成功｜主播={info.anchor_name or '-'}｜清晰度={info.quality or '原始'}｜{info.stream_host}")
            self._spawn_ffmpeg_locked(info, target)

    def _spawn_ffmpeg_locked(self, info: StreamInfo, item: dict) -> None:
        key = re.sub(r"[^A-Za-z0-9_-]", "_", item.get("id", "room"))[:64]
        room_dir = HLS_DIR / key
        if room_dir.exists():
            shutil.rmtree(room_dir, ignore_errors=True)
        room_dir.mkdir(parents=True, exist_ok=True)

        headers = ffmpeg_headers(bool(self.cfg.get("android_client", True)))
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
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            log("INFO", f"ffmpeg 已启动，开始拉流切片（房间 {key}）")
            self._log_thread = threading.Thread(
                target=self._pump_ffmpeg_log,
                args=(self.proc,),
                daemon=True,
            )
            self._log_thread.start()
        except FileNotFoundError:
            self.message = "未找到 ffmpeg，请检查镜像"
            self.stream_info.error = "未找到 ffmpeg"
            self.last_error = "未找到 ffmpeg，请检查镜像"
            log("ERROR", self.last_error)

    def _pump_ffmpeg_log(self, proc: subprocess.Popen) -> None:
        """后台线程逐行读 ffmpeg stderr → 内存日志 + stdout（不落盘）。"""
        try:
            assert proc.stderr is not None
            for raw in iter(proc.stderr.readline, ""):
                line = raw.rstrip()
                if not line:
                    continue
                lower = line.lower()
                # ffmpeg 的 error/failed/403/404 等单独标记成 WARN/ERROR，便于筛选失败原因
                if any(k in lower for k in ("error", "failed", "invalid", "403", "404", "connection refused", "timed out")):
                    log("ERROR", line, source="ffmpeg")
                else:
                    log("INFO", line, source="ffmpeg")
        except Exception:  # noqa: BLE001 - 线程内异常不影响守护
            pass

    def _collect_recent_error(self) -> str:
        """从本次切换之后的 ffmpeg 错误日志里提取失败原因。"""
        from .logbuf import last_error
        return (last_error(after_seq=self.error_seq) or "").strip()

    async def _kill_ffmpeg(self) -> None:
        proc = self.proc
        self.proc = None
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
        # 关闭 stderr 管道，释放日志线程
        if proc is not None and proc.stderr is not None:
            try:
                proc.stderr.close()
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
                "auto_discover", "discover_category", "android_client",
                "schedule_enabled", "schedule_start", "schedule_stop",
            ):
                if key in patch and patch[key] is not None:
                    self.cfg[key] = patch[key]
            self.cfg = save_config(self.cfg)
            if any(k in patch for k in ("schedule_enabled", "schedule_start", "schedule_stop")):
                self._schedule_dirty = True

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
            log("INFO", f"设置变更：自动发现={'开' if self.cfg.get('auto_discover') else '关'}，分类={self.cfg.get('discover_category')}，将立即切换直播")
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
        log("INFO", "用户停止了后台拉流")
        await self._kill_ffmpeg()

    async def play(self) -> None:
        async with self._lock:
            self.playback_enabled = True
            self._force_switch = True
            self._retry_after = 0.0
            self.last_error = ""
            if not self.items and not self.cfg.get("auto_discover"):
                self.message = "播放列表为空"
        log("INFO", "用户恢复了后台拉流")

    @staticmethod
    def _room_id(input_url: str, item_id: str) -> str:
        """从直播间链接或发现条目 id 中提取房间号。"""
        m = re.search(r"/(\d{6,})", input_url or "")
        if m:
            return m.group(1)
        m = re.search(r"discovered-(\d+)", item_id or "")
        return m.group(1) if m else ""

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
                "room_id": self._room_id(item.get("input", ""), item.get("id", "")),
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
        in_window = self._in_schedule_window()
        sched = self._next_schedule_info()
        return {
            "running": bool(self.playback_enabled and alive and in_window),
            "ffmpeg_alive": alive,
            "auto_rotate": self.cfg["auto_rotate"],
            "rotate_seconds": self.cfg["rotate_seconds"],
            "quality": self.cfg["quality"],
            "auto_discover": bool(self.cfg.get("auto_discover")),
            "discover_category": self.cfg.get("discover_category", "game"),
            "android_client": bool(self.cfg.get("android_client", True)),
            "schedule_enabled": bool(self.cfg.get("schedule_enabled")),
            "schedule_start": self.cfg.get("schedule_start", "08:00"),
            "schedule_stop": self.cfg.get("schedule_stop", "23:00"),
            "in_schedule_window": in_window,
            "schedule_next_change": sched["next_change"],
            "schedule_next_action": sched["next_action"],
            "current": current,
            "last_error": self.last_error,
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
