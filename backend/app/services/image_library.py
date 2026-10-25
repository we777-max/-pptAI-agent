"""Stock image sourcing: Pexels (with API key) first, Openverse (keyless) as fallback.

Search results are filtered to direct image URLs; downloads are restricted to
https and non-private hosts so a malicious search result cannot probe the
internal network.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

import httpx

from ..clock import utcnow
from ..config import Settings

logger = logging.getLogger(__name__)

_USER_AGENT = "deckly-ppt-agent/0.1 (image sourcing)"
_ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
_PRIVATE_HOSTS = re.compile(r"^(localhost|127\.|10\.|192\.168\.|169\.254\.|0\.0\.0\.0|\[::1\])", re.IGNORECASE)


class ImageLibraryError(RuntimeError):
    pass


def search_images(
    query: str, *, settings: Settings, limit: int = 4, transport: httpx.BaseTransport | None = None
) -> list[dict]:
    """Return up to `limit` entries: {url, source, credit}."""
    query = (query or "").strip()[:120]
    if not query:
        return []
    key = (settings.pexels_api_key or "").strip()
    if key:
        try:
            return _search_pexels(query, key, settings, limit, transport)
        except Exception as exc:
            logger.warning("Pexels search failed (%s); falling back to Openverse", exc)
    return _search_openverse(query, settings, limit, transport)


def _search_pexels(
    query: str,
    key: str,
    settings: Settings,
    limit: int,
    transport: httpx.BaseTransport | None,
) -> list[dict]:
    response = _http_get(
        "https://api.pexels.com/v1/search",
        params={"query": query, "per_page": limit, "orientation": "landscape"},
        headers={"Authorization": key, "User-Agent": _USER_AGENT},
        settings=settings,
        transport=transport,
    )
    photos = response.get("photos") or []
    results: list[dict] = []
    for item in photos:
        src = (item.get("src") or {}).get("large") or (item.get("src") or {}).get("original")
        if not src:
            continue
        results.append(
            {
                "url": str(src),
                "source": "pexels",
                "credit": str(item.get("photographer") or ""),
            }
        )
    return results


def _search_openverse(
    query: str,
    settings: Settings,
    limit: int,
    transport: httpx.BaseTransport | None,
) -> list[dict]:
    response = _http_get(
        "https://api.openverse.org/v1/images/",
        params={"q": query, "page_size": limit, "aspect_ratio": "wide"},
        headers={"User-Agent": _USER_AGENT},
        settings=settings,
        transport=transport,
    )
    results: list[dict] = []
    for item in response.get("results") or []:
        url = item.get("url")
        if not url:
            continue
        results.append(
            {
                "url": str(url),
                "source": "openverse",
                "credit": str(item.get("creator") or item.get("source") or ""),
            }
        )
    return results


def _http_get(
    url: str,
    *,
    params: dict,
    headers: dict,
    settings: Settings,
    transport: httpx.BaseTransport | None,
) -> dict:
    try:
        # 图库均为外网服务，继承系统代理（桌面环境直连国外源站通常超时）；
        # 内网防护由 _validate_download_url 负责，与代理无关。
        with httpx.Client(
            timeout=settings.image_library_timeout_seconds,
            transport=transport,
            trust_env=True,
            follow_redirects=True,
        ) as client:
            response = client.get(url, params=params, headers=headers)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ImageLibraryError(f"图库请求失败：{exc}") from exc


def _validate_download_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ImageLibraryError("图片地址必须是 https 链接")
    if _PRIVATE_HOSTS.match(parsed.hostname or ""):
        raise ImageLibraryError("禁止下载内网地址的图片")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, 443)}
    except OSError as exc:
        raise ImageLibraryError(f"图片主机无法解析：{exc}") from exc
    for value in addresses:
        ip = ipaddress.ip_address(value)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise ImageLibraryError("禁止下载内网地址的图片")


def download_image(
    url: str,
    *,
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Download a stock photo into OUTPUT_DIR/images and return the local path."""
    _validate_download_url(url)
    try:
        with httpx.Client(
            timeout=settings.image_library_timeout_seconds,
            transport=transport,
            trust_env=True,
            follow_redirects=True,
        ) as client:
            with client.stream("GET", url, headers={"User-Agent": _USER_AGENT}) as response:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                suffix = next(
                    (item for item in _ALLOWED_SUFFIXES if item in content_type or url.lower().endswith(item)),
                    ".jpg",
                )
                target_dir = Path(settings.output_dir) / "images"
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / f"stock-{utcnow().strftime('%Y%m%d%H%M%S%f')}{suffix}"
                written = 0
                max_bytes = settings.attachment_max_bytes
                with target.open("wb") as file:
                    for chunk in response.iter_bytes(65536):
                        written += len(chunk)
                        if written > max_bytes:
                            raise ImageLibraryError("图片超过大小限制")
                        file.write(chunk)
    except ImageLibraryError:
        raise
    except httpx.HTTPError as exc:
        raise ImageLibraryError(f"图片下载失败：{exc}") from exc
    return target
