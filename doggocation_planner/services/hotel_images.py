"""Lightweight, SSRF-safe OpenGraph image lookup for live hotel shortlist cards."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from doggocation_planner.schemas import HotelCandidate, RankedHotel

logger = logging.getLogger(__name__)

_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"""([a-zA-Z0-9:_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_BAD_IMAGE_PATTERNS = (
    "favicon",
    "sprite",
    "pixel",
    "blank.",
    "spacer",
    "placeholder",
    "logo",
    "icon",
    "badge",
    "flag",
    ".svg",
    ".ico",
)
_AGGREGATOR_HOSTS = (
    "vertexaisearch.cloud.google.com",
    "google.com",
    "booking.com",
    "tripadvisor.",
    "expedia.",
    "kayak.",
    "agoda.",
    "hotels.com",
    "holidaycheck.",
)
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def is_safe_public_https_url(url: str) -> bool:
    """Return True only when url uses https and resolves to global (non-private) IPs."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_global
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            if not ipaddress.ip_address(addr).is_global:
                return False
        except ValueError:
            return False
    return True


def extract_og_image_url(html_text: str, page_url: str) -> str | None:
    """Extract the best OpenGraph or Twitter card image URL from an HTML snippet."""
    best: str | None = None
    for match in _META_TAG_RE.finditer(html_text):
        attrs: dict[str, str] = {}
        for am in _ATTR_RE.finditer(match.group(0)):
            key = am.group(1).lower()
            val = am.group(2) or am.group(3) or am.group(4) or ""
            attrs[key] = html.unescape(val.strip())
        prop = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content", "")
        if not content:
            continue
        if prop in {"og:image", "og:image:secure_url", "twitter:image", "twitter:image:src"}:
            candidate = urljoin(page_url, content)
            low = candidate.lower()
            if not low.startswith("https://"):
                continue
            if any(bad in low for bad in _BAD_IMAGE_PATTERNS):
                continue
            if prop in {"og:image", "og:image:secure_url"}:
                return candidate
            if best is None:
                best = candidate
    if best:
        return best
    # Fallback: first clean landscape-like JPEG/WebP hero <img> on the hotel's page
    for match in _IMG_TAG_RE.finditer(html_text):
        attrs = {}
        for am in _ATTR_RE.finditer(match.group(0)):
            key = am.group(1).lower()
            val = am.group(2) or am.group(3) or am.group(4) or ""
            attrs[key] = html.unescape(val.strip())
        src = attrs.get("src") or attrs.get("data-src") or ""
        if not src or src.startswith("data:"):
            continue
        candidate = urljoin(page_url, src)
        low = candidate.lower()
        if not low.startswith("https://"):
            continue
        if not any(ext in low for ext in (".jpg", ".jpeg", ".webp")):
            continue
        if any(bad in low for bad in _BAD_IMAGE_PATTERNS):
            continue
        return candidate
    return None


def _candidate_source_urls(candidate: HotelCandidate) -> list[str]:
    """Collect up to 3 distinct https URLs for a hotel, including its homepage root."""
    urls: list[str] = []
    for field in (
        candidate.dogs_allowed,
        candidate.room_price_per_night_eur,
        candidate.dog_fee_eur,
        candidate.dog_amenities,
        candidate.room_size_sqm,
        candidate.traveller_rating,
    ):
        url = (field.source_url or "").strip() if field else ""
        if url.startswith("https://") and url not in urls:
            urls.append(url)
    # Prefer direct hotel pages over grounding redirect URLs when both exist
    urls.sort(key=lambda u: ("vertexaisearch.cloud.google.com" in u, u))
    expanded: list[str] = []
    for url in urls:
        if url not in expanded:
            expanded.append(url)
        host = (urlparse(url).hostname or "").lower()
        if host and not any(agg in host for agg in _AGGREGATOR_HOSTS):
            root = f"https://{host}/"
            if root not in expanded:
                expanded.append(root)
    return expanded[:3]


async def _fetch_hotel_image(
    client: httpx.AsyncClient,
    candidate: HotelCandidate,
) -> str | None:
    if candidate.image_url:
        return candidate.image_url
    urls = _candidate_source_urls(candidate)
    for url in urls:
        safe = await asyncio.to_thread(is_safe_public_https_url, url)
        if not safe:
            continue
        try:
            async with client.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    continue
                ctype = (resp.headers.get("content-type") or "").lower()
                if "html" not in ctype and "xhtml" not in ctype:
                    continue
                final_url = str(resp.url)
                if not final_url.startswith("https://"):
                    continue
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= 160_000:
                        break
                snippet = b"".join(chunks).decode("utf-8", errors="ignore")
                img = extract_og_image_url(snippet, final_url)
                if img:
                    return img
        except Exception as exc:  # noqa: BLE001
            logger.debug("Hotel image lookup skipped for %s: %s", candidate.name, exc)
            continue
    return None


async def enrich_shortlist_images(
    shortlist: list[RankedHotel],
    *,
    timeout_seconds: float = 3.5,
) -> list[RankedHotel]:
    """Fetch OpenGraph photos in parallel for shortlisted live hotels within a tight timeout."""
    if not shortlist:
        return shortlist
    headers = {"User-Agent": _USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds, connect=2.0),
            follow_redirects=True,
            max_redirects=4,
            headers=headers,
        ) as client:
            tasks = [_fetch_hotel_image(client, item.candidate) for item in shortlist]
            results = await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=timeout_seconds + 1.5,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Shortlist image enrichment timed out or failed: %s", exc)
        return shortlist

    enriched: list[RankedHotel] = []
    for item, res in zip(shortlist, results, strict=False):
        if isinstance(res, str) and res.startswith("https://"):
            updated_cand = item.candidate.model_copy(update={"image_url": res})
            enriched.append(item.model_copy(update={"candidate": updated_cand}))
        else:
            enriched.append(item)
    return enriched
