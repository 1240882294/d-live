"""把用户输入的链接解析成 ffmpeg 可直接拉取的流地址。

- 直链（.m3u8 / .flv / .mp4）：原样使用，零解析成本。
- 抖音分享链接 / 直播间链接：交给开源库 streamget 解析公开直播流地址。
  仅解析用户自己有权观看的公开直播，不绕过任何访问控制或加密。
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from urllib.parse import urlparse

DEFAULT_QUALITY = "OD"


@dataclass
class StreamInfo:
    url: str = ""
    anchor_name: str = ""
    title: str = ""
    quality: str = ""
    kind: str = ""          # hls / flv / mp4 / direct
    is_live: bool = False
    stream_host: str = ""
    error: str = ""


def guess_kind(raw: str) -> str:
    """根据输入形状判断是直链还是页面链接。"""
    value = raw.strip().lower()
    path = urlparse(value).path
    if path.endswith(".m3u8"):
        return "hls"
    if path.endswith(".flv"):
        return "flv"
    if path.endswith(".mp4"):
        return "mp4"
    if "live.douyin.com" in value or "v.douyin.com" in value or "douyin.com" in value:
        return "page"
    return "page"


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc
    except Exception:
        return ""


def _direct_info(raw: str, name: str, kind: str) -> StreamInfo:
    return StreamInfo(
        url=raw.strip(),
        anchor_name=name or "直链直播",
        title="",
        quality="原始",
        kind=kind,
        is_live=True,
        stream_host=_host(raw),
    )


async def resolve_stream(input_url: str, quality: str = DEFAULT_QUALITY, name: str = "") -> StreamInfo:
    """解析输入，返回可用于 ffmpeg 的流信息。失败时 error 非空。"""
    input_url = (input_url or "").strip()
    if not input_url:
        return StreamInfo(error="链接为空")

    kind = guess_kind(input_url)
    if kind in {"hls", "flv", "mp4"}:
        return _direct_info(input_url, name, kind)

    try:
        from streamget import DouyinLiveStream  # 延迟导入，直链模式无需加载

        live = DouyinLiveStream(
            cookies=os.getenv("DOUYIN_COOKIES") or None,
            proxy_addr=os.getenv("DOUYIN_PROXY") or None,
        )
        data = await asyncio.wait_for(
            live.fetch_web_stream_data(input_url), timeout=25
        )
        stream_obj = await asyncio.wait_for(
            live.fetch_stream_url(data, quality or DEFAULT_QUALITY), timeout=25
        )
    except Exception as exc:  # noqa: BLE001 - 解析失败要转成用户可读状态
        return StreamInfo(error=f"解析失败：{exc}")

    if not getattr(stream_obj, "is_live", False):
        return StreamInfo(
            anchor_name=getattr(stream_obj, "anchor_name", "") or name,
            error="主播未开播、链接已失效或需要登录 Cookie",
        )

    m3u8 = getattr(stream_obj, "m3u8_url", "") or ""
    flv = getattr(stream_obj, "flv_url", "") or ""
    url = m3u8 or flv
    if not url:
        return StreamInfo(
            anchor_name=getattr(stream_obj, "anchor_name", "") or name,
            error="未能获取到可用的拉流地址",
        )

    # 抖音 CDN 返回的 http 地址通常需要换成 https，且要带 Referer
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]

    return StreamInfo(
        url=url,
        anchor_name=getattr(stream_obj, "anchor_name", "") or name,
        title=getattr(stream_obj, "title", "") or "",
        quality=str(getattr(stream_obj, "quality", "") or quality),
        kind="hls" if m3u8 else "flv",
        is_live=True,
        stream_host=_host(url),
    )
