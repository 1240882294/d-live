"""把用户输入的链接解析成 ffmpeg 可直接拉取的流地址。

- 直链（.m3u8 / .flv / .mp4）：原样使用，零解析成本。
- 抖音分享链接 / 直播间链接：交给开源库 streamget 解析公开直播流地址。
  仅解析用户自己有权观看的公开直播，不绕过任何访问控制或加密。
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

DEFAULT_QUALITY = "OD"

# 伪装安卓手机客户端的请求参数（与 streamget 的 a_bogus 签名绑定）
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
# 与 ffmpeg 拉流一致的安卓请求头
ANDROID_FFMPEG_HEADERS = (
    "Referer: https://live.douyin.com/\r\n"
    f"User-Agent: {ANDROID_UA}\r\n"
)
PC_FFMPEG_HEADERS = (
    "Referer: https://live.douyin.com/\r\n"
    "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36\r\n"
)


def ffmpeg_headers(android_client: bool = True) -> str:
    """返回 ffmpeg 拉流使用的请求头。"""
    return ANDROID_FFMPEG_HEADERS if android_client else PC_FFMPEG_HEADERS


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


async def _resolve_android(
    live, input_url: str, quality: str
):
    """以安卓手机 UA + 移动端参数请求抖音 web enter 接口，签名与 UA 绑定。"""
    import json
    import urllib.parse

    from streamget.platforms.douyin.ab_sign import ab_sign
    from streamget.requests.async_http import async_req

    web_rid = input_url.split("?")[0].rsplit("/", maxsplit=1)[-1]
    cookies = os.getenv("DOUYIN_COOKIES") or ""
    # 没配置 Cookie 时，使用 streamget 内置的基础 ttwid，避免风控
    if "ttwid=" not in cookies:
        cookies = (
            "ttwid=1%7CmDcInbJ7AJ-2PGtsgrG4xj7SOiNMzePqQBF1LMO2Qkg%7C"
            "1761107324%7Cbbf97c2cd9f8eae8e8c36db4ef50c323deaa4b161179170aaf659590867c162d"
        )
    headers = {
        "referer": "https://live.douyin.com/",
        "user-agent": ANDROID_UA,
        "accept-language": "zh-CN,zh;q=0.9",
        "cookie": cookies,
    }
    params = {
        "aid": "6383",
        "app_name": "douyin_web",
        "live_id": "1",
        "device_platform": "android",
        "language": "zh-CN",
        "browser_language": "zh-CN",
        "browser_platform": "Linux; Android 13",
        "browser_name": "Chrome",
        "browser_version": "116.0.0.0",
        "web_rid": web_rid,
        "is_need_double_stream": "false",
        "msToken": "",
    }
    api = "https://live.douyin.com/webcast/room/web/enter/?" + urllib.parse.urlencode(params)
    api += "&a_bogus=" + ab_sign(urllib.parse.urlparse(api).query, ANDROID_UA)
    raw = await async_req(api, proxy_addr=live.proxy_addr, headers=headers)
    if not raw:
        raise RuntimeError("安卓端请求触发风控")
    j = json.loads(raw)
    d = j.get("data") or {}
    rooms = d.get("data") or []
    if not rooms:
        raise RuntimeError(j.get("status_message") or d.get("prompts") or "安卓端未获取到直播数据")
    room_data = rooms[0]
    room_data["anchor_name"] = (d.get("user") or {}).get("nickname") or ""
    room_data["live_url"] = "https://live.douyin.com/" + str(web_rid)
    return await live.fetch_stream_url(room_data, quality or DEFAULT_QUALITY)


async def resolve_stream(
    input_url: str,
    quality: str = DEFAULT_QUALITY,
    name: str = "",
    android_client: bool = True,
) -> StreamInfo:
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
        stream_obj = None
        last_exc: Optional[Exception] = None
        # 安卓伪装优先，失败自动回退 streamget 默认 PC 解析
        attempts = ["android", "web"] if android_client else ["web"]
        for mode in attempts:
            try:
                if mode == "android":
                    stream_obj = await asyncio.wait_for(
                        _resolve_android(live, input_url, quality), timeout=25
                    )
                else:
                    data = await asyncio.wait_for(
                        live.fetch_web_stream_data(input_url), timeout=25
                    )
                    stream_obj = await asyncio.wait_for(
                        live.fetch_stream_url(data, quality or DEFAULT_QUALITY), timeout=25
                    )
                if getattr(stream_obj, "is_live", False):
                    break
            except Exception as exc:  # noqa: BLE001 - 尝试下一种模式
                last_exc = exc
                continue
        if stream_obj is None:
            raise last_exc or RuntimeError("未能解析直播地址")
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
