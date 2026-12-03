"""Pinterest image search without the official API (via the public search endpoint)."""
import asyncio
import json
import os
import time

import aiohttp

SEARCH_URL = "https://www.pinterest.com/resource/BaseSearchResource/get/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "X-Pinterest-PWS-Handler": "www/search/[scope].js",
}


def _best_image(pin: dict) -> str | None:
    images = pin.get("images") or {}
    for key in ("736x", "orig", "474x", "236x"):
        if key in images and images[key].get("url"):
            return images[key]["url"]
    return None


CACHE_TTL = 600  # seconds: identical searches within 10 minutes don't hit Pinterest again
CACHE_MAX = 500  # max cached queries
MAX_PAGES = 8
# Whole bot: at most this many searches talk to Pinterest at the same time, the rest wait in a queue
PINTEREST_CONCURRENCY = int(os.getenv("PINTEREST_CONCURRENCY", "4"))
_pinterest_slots = asyncio.Semaphore(PINTEREST_CONCURRENCY)

_cache: dict[tuple[str, int], tuple[float, list[dict]]] = {}
_in_flight: dict[tuple[str, int], asyncio.Future] = {}
_session: aiohttp.ClientSession | None = None


def _get_session() -> aiohttp.ClientSession:
    """One shared HTTP session (connection reuse) instead of a new one per search."""
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(headers=HEADERS, timeout=aiohttp.ClientTimeout(total=20))
    return _session


async def search_pins(query: str, limit: int = 50) -> list[dict]:
    """Returns a list of {'image': url, 'link': pin_url, 'title': str}, cached for CACHE_TTL seconds.

    If the same search is already running, waits for it instead of asking Pinterest twice.
    """
    key = (query.strip().lower(), limit)
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return [dict(p) for p in hit[1]]

    if key in _in_flight:
        pins = await asyncio.shield(_in_flight[key])
        return [dict(p) for p in pins]

    fut = asyncio.get_running_loop().create_future()
    _in_flight[key] = fut
    try:
        async with _pinterest_slots:
            pins = await _fetch_pins(query, limit)
        if pins:  # don't cache failures
            if len(_cache) >= CACHE_MAX:
                for old in sorted(_cache, key=lambda k: _cache[k][0])[: CACHE_MAX // 5]:
                    del _cache[old]
            _cache[key] = (time.monotonic(), pins)
        fut.set_result(pins)
    except Exception as e:
        fut.set_exception(e)
        fut.exception()  # mark as retrieved so asyncio doesn't warn when nobody else waits
        raise
    finally:
        del _in_flight[key]
    return [dict(p) for p in pins]


async def _fetch_pins(query: str, limit: int) -> list[dict]:
    results: list[dict] = []
    bookmark = None
    session = _get_session()
    for _ in range(MAX_PAGES):
        if len(results) >= limit:
            break
        options = {"query": query, "scope": "pins", "rs": "typed"}
        if bookmark:
            options["bookmarks"] = [bookmark]
        params = {
            "source_url": f"/search/pins/?q={query}",
            "data": json.dumps({"options": options, "context": {}}),
        }
        async with session.get(SEARCH_URL, params=params) as resp:
            if resp.status != 200:
                break
            data = await resp.json(content_type=None)

        rr = data.get("resource_response", {})
        items = (rr.get("data") or {}).get("results") or []
        for pin in items:
            img = _best_image(pin)
            if not img:
                continue
            results.append({
                "image": img,
                "link": f"https://www.pinterest.com/pin/{pin['id']}/" if str(pin.get("id", "")).isdigit() else None,
                "title": (pin.get("grid_title") or pin.get("title") or "").strip()[:200],
            })
        bookmark = rr.get("bookmark")
        if not items or not bookmark or bookmark == "-end-":
            break

    # remove duplicates
    seen, unique = set(), []
    for r in results:
        if r["image"] not in seen:
            seen.add(r["image"])
            unique.append(r)
    return unique[:limit]
