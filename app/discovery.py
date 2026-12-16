"""抖音直播分区发现：拉取指定分区的公开直播列表，随机挑一个直播间。

- 仅读取 live.douyin.com 分区页公开展示的直播列表，不涉及登录、付费或访问控制。
- 复用 streamget 内置的 ab_sign 动态生成 a_bogus 签名，避免硬编码签名失效。
- 返回的 web_rid 拼成直播间链接后，交给 resolver 用与手动输入完全相同的方式解析。
"""
from __future__ import annotations

import asyncio
import random
import string
import urllib.parse
from dataclasses import dataclass
from typing import List, Optional

import requests

# 游戏大类 id 为 103（来自 live.douyin.com 首页内嵌分类树）
GAME_PARTITION = "103"
LIST_API = "https://live.douyin.com/webcast/web/partition/detail/room/v2/"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# 可选的分区（一级大类），游戏为默认
CATEGORIES = {
    "game": {"label": "游戏", "partition": "103", "partition_type": "4"},
    "chat": {"label": "聊天", "partition": "101", "partition_type": "4"},
    "music": {"label": "音乐", "partition": "102", "partition_type": "4"},
    "life": {"label": "生活", "partition": "107", "partition_type": "4"},
    "sport": {"label": "运动", "partition": "108", "partition_type": "4"},
}


@dataclass
class DiscoveredRoom:
    web_rid: str
    title: str = ""
    anchor: str = ""

    @property
    def url(self) -> str:
        return f"https://live.douyin.com/{self.web_rid}"

    @property
    def display_name(self) -> str:
        parts = [p for p in (self.anchor, self.title) if p]
        return " · ".join(parts) if parts else f"直播间 {self.web_rid}"


def _ms_token(length: int = 96) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def _fetch_partition_sync(
    partition: str,
    partition_type: str,
    offset: int = 0,
    count: int = 30,
    cookies: str = "",
    proxy: Optional[str] = None,
) -> List[DiscoveredRoom]:
    """同步拉取一页分区直播列表。失败时返回空列表，由调用方处理降级。"""
    from streamget.platforms.douyin.ab_sign import ab_sign

    session = requests.Session()
    headers = {
        "User-Agent": UA,
        "Referer": "https://live.douyin.com/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookies:
        headers["Cookie"] = cookies
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}

    # 先访问首页，让服务端下发游客态 ttwid（部分请求需要）
    try:
        session.get("https://live.douyin.com/", headers=headers, timeout=12)
    except Exception:  # noqa: BLE001 - 首页访问失败不应阻断列表请求
        pass

    params = [
        ("aid", "6383"),
        ("app_name", "douyin_web"),
        ("live_id", "1"),
        ("device_platform", "web"),
        ("language", "zh-CN"),
        ("enter_from", "web_homepage_hot"),
        ("cookie_enabled", "true"),
        ("screen_width", "1920"),
        ("screen_height", "1080"),
        ("browser_language", "zh-CN"),
        ("browser_platform", "MacIntel"),
        ("browser_name", "Chrome"),
        ("browser_version", "124.0.0.0"),
        ("count", str(count)),
        ("offset", str(offset)),
        ("partition", partition),
        ("partition_type", partition_type),
        ("req_from", "2"),
        ("msToken", _ms_token()),
    ]
    query = urllib.parse.urlencode(params)
    sign = ab_sign(query, UA)
    url = LIST_API + "?" + query + "&a_bogus=" + urllib.parse.quote(str(sign))

    resp = session.get(url, headers=headers, timeout=15)
    payload = resp.json()
    if payload.get("status_code") != 0:
        return []

    data = payload.get("data") or {}
    rooms: List[DiscoveredRoom] = []
    for entry in data.get("data") or []:
        rid = str(entry.get("web_rid") or "").strip()
        if not rid or not rid.isdigit():
            continue
        room = entry.get("room") or {}
        owner = room.get("owner") or {}
        rooms.append(
            DiscoveredRoom(
                web_rid=rid,
                title=str(room.get("title") or "").strip(),
                anchor=str(owner.get("nickname") or "").strip(),
            )
        )
    return rooms


async def fetch_partition_rooms(
    category: str = "game",
    cookies: str = "",
    proxy: Optional[str] = None,
) -> List[DiscoveredRoom]:
    """异步拉取分区直播列表，放到线程中执行以免阻塞事件循环。"""
    cat = CATEGORIES.get(category, CATEGORIES["game"])
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                _fetch_partition_sync,
                cat["partition"],
                cat["partition_type"],
                0,
                30,
                cookies,
                proxy,
            ),
            timeout=40,
        )
    except Exception:  # noqa: BLE001 - 发现失败交给上层降级
        return []


async def pick_random_room(
    category: str = "game",
    cookies: str = "",
    proxy: Optional[str] = None,
    exclude_rids: Optional[set] = None,
) -> Optional[DiscoveredRoom]:
    """从分区随机挑一个直播间，尽量避开最近已播过的房间。"""
    rooms = await fetch_partition_rooms(category, cookies, proxy)
    if not rooms:
        return None
    exclude = exclude_rids or set()
    fresh = [r for r in rooms if r.web_rid not in exclude]
    pool = fresh or rooms
    return random.choice(pool)
