"""Conservative availability checks for already imported listing sources."""
from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from fastapi import FastAPI

from app.main import USER_AGENT
from app.maintenance import archive_stale
from app.storage import connect, get_house, list_houses, list_sources

CHECK_INTERVAL = 8 * 60 * 60
HTTP_TIMEOUT = 10
WILLHABEN = {"www.willhaben.at", "willhaben.at"}
RECOGNIZED = WILLHABEN | {
    "www.remax.at", "remax.at", "www.immobilienscout24.at", "immobilienscout24.at",
    "www.sreal.at", "sreal.at", "www.immowelt.at", "immowelt.at",
}


def supported_source(url: str) -> bool:
    try:
        p = urlsplit(url)
        if p.scheme != "https" or p.hostname not in RECOGNIZED or p.username or p.password or p.port not in (443, None):
            return False
    except ValueError:
        return False
    if p.hostname in WILLHABEN:
        return bool(re.match(r"^/iad/immobilien/d/.+-\d{7,}/?$", p.path))
    return bool(re.search(r"/(?:expose|objekt|immobilie)/|/\d{4}-\d{3,}/?$", p.path, re.I))


def offline_signal(url: str, status: int, location: str | None = None) -> str | None:
    """Only explicit expiration, never timeouts, bot screens or absent search results."""
    if not supported_source(url):
        return None
    if status == 410:
        return "HTTP 410 (Inserat dauerhaft entfernt)"
    p = urlsplit(url)
    if p.hostname in WILLHABEN and status in {301, 302, 303, 307, 308} and location:
        try:
            target = urlsplit(urljoin(url, location))
        except ValueError:
            return None
        ad_id = re.search(r"-(\d{7,})/?$", p.path)
        if (ad_id and target.scheme == "https" and target.hostname in WILLHABEN and not target.username
                and target.path.startswith("/iad/immobilien/") and not target.path.startswith("/iad/immobilien/d/")
                and parse_qs(target.query).get("fromExpiredAdId") == [ad_id[1]]):
            return "Willhaben meldet ausdrücklich abgelaufen (Inserat " + ad_id[1] + ")"
    return None


def source_urls(sources: list[dict]) -> list[tuple[str, str]]:
    return sorted(
        (str(s["id"]), str(s.get("source_url") or "").strip())
        for s in sources if str(s.get("source_url") or "").strip().lower().startswith(("http://", "https://"))
    )


def ensure_availability_schema() -> None:
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS house_listing_availability (
            source_id TEXT PRIMARY KEY, source_url TEXT NOT NULL, observed_at INTEGER NOT NULL,
            consecutive_offline INTEGER NOT NULL, signal TEXT)""")


def record_observation(source_id: str, url: str, signal: str | None, checked_at: int) -> None:
    with connect() as db:
        old = db.execute("SELECT * FROM house_listing_availability WHERE source_id = ?", (source_id,)).fetchone()
        same = old and old["source_url"] == url
        if same and checked_at - old["observed_at"] < CHECK_INTERVAL:
            return
        count = (1 + old["consecutive_offline"] if same else 1) if signal else 0
        db.execute("INSERT OR REPLACE INTO house_listing_availability VALUES (?, ?, ?, ?, ?)",
                   (source_id, url, checked_at, count, signal))


def ready_to_archive(sources: list[tuple[str, str]], now: int) -> bool:
    if not sources or not all(supported_source(url) for _, url in sources):
        return False
    with connect() as db:
        for sid, url in sources:
            hit = db.execute("SELECT * FROM house_listing_availability WHERE source_id = ?", (sid,)).fetchone()
            if (not hit or hit["source_url"] != url or hit["consecutive_offline"] < 2 or not hit["signal"]
                    or now - hit["observed_at"] > 2 * CHECK_INTERVAL):
                return False
    return True


async def check_listings_once() -> int:
    checked_at = int(time.time())
    archived = 0
    with connect() as db:
        recent = {r["source_id"]: (r["source_url"], r["observed_at"]) for r in
                  db.execute("SELECT source_id, source_url, observed_at FROM house_listing_availability")}
        # Observations of removed/merged sources are no longer relevant.
        db.execute("DELETE FROM house_listing_availability WHERE source_id NOT IN (SELECT id FROM listing_sources)")
    async with httpx.AsyncClient(follow_redirects=False, timeout=HTTP_TIMEOUT,
                                 headers={"User-Agent": USER_AGENT}) as client:
        for house in list_houses():
            if house.get("status") in {"rejected", "merged"}:
                continue
            house_id = house["id"]
            sources = source_urls(list_sources(house_id))
            if not sources or not all(supported_source(url) for _, url in sources):
                continue
            for sid, url in sources:
                previous = recent.get(sid)
                if not supported_source(url) or (previous and previous[0] == url and checked_at - previous[1] < CHECK_INTERVAL):
                    continue
                try:
                    async with client.stream("GET", url) as response:
                        signal = offline_signal(url, response.status_code, response.headers.get("Location"))
                except httpx.HTTPError:
                    signal = None
                record_observation(sid, url, signal, checked_at)
                await asyncio.sleep(.8)
            current = get_house(house_id)
            if (current and current.get("status") not in {"rejected", "merged"}
                    and current.get("updated_at") == house.get("updated_at")
                    and source_urls(list_sources(house_id)) == sources
                    and ready_to_archive(sources, checked_at)):
                result = archive_stale(house_id, "Alle bekannten Inseratslinks meldeten bei zwei getrennten Prüfungen ausdrücklich abgelaufen oder dauerhaft entfernt. Das belegt keinen Verkauf.")
                archived += int(bool(result.get("archived")))
    return archived


def register_listing_availability(app: FastAPI) -> None:
    ensure_availability_schema()
    task = None

    async def run() -> None:
        await asyncio.sleep(90)
        while True:
            try:
                archived = await check_listings_once()
                if archived:
                    print(f"HausCheck: {archived} nicht mehr veröffentlichte Hausakten archiviert.", flush=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"HausCheck Verfügbarkeitsprüfung: {type(exc).__name__}", flush=True)
            await asyncio.sleep(CHECK_INTERVAL)

    @app.on_event("startup")
    async def start_checks() -> None:
        nonlocal task
        if task is None or task.done():
            task = asyncio.create_task(run())

    @app.on_event("shutdown")
    async def stop_checks() -> None:
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
