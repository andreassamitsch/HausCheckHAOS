"""Private map of confirmed house addresses; no inferred village-centre pins."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.house_manage import researched_location
from app.house_merge import effective_local_cover
from app.modern_ui import icon, modern_layout
from app.storage import connect, get_house, list_houses
from app.ui_helpers import esc, format_eur, house_score_result, value_float

ASSETS = Path(__file__).with_name("map_assets")
BEV = "https://kataster.bev.gv.at/at.gv.bev.kataster/api/all/"
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
NUMBER = r"\d+[A-Za-z]?(?:[/\-]\d+[A-Za-z]?)?"


def normalized(value: object) -> str:
    return re.sub(r"[\W_]+", "", str(value or "").casefold())


def address_parts(address: str, locality: str) -> tuple[str, str, list[str]] | None:
    address = re.sub(r",?\s*(?:Österreich|Austria)\s*$", "", address, flags=re.I)
    postal = re.search(r"(?:,\s*|\s+)(\d{4})(?=\s+\D|$)", address)
    if postal:
        street_line, postcode = address[:postal.start()].strip(), postal.group(1)
    else:
        fallback = re.search(r"\b(\d{4})\b", locality)
        if not fallback:
            return None
        street_line, postcode = address.split(",")[0].strip(), fallback.group(1)

    m = re.fullmatch(rf"(.+?)\s+({NUMBER})(?:\s+(?:und|&)\s+({NUMBER}))?", street_line)
    if not m:
        return None
    return postcode, m[1], [m[2]] + ([m[3]] if m[3] else [])


def exact_point(features: list, postcode: str, street: str, number: str) -> list[float] | None:
    matches = set()
    for feature in features:
        props = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        if str(props.get("objectType")) != "11" or str(props.get("plz")) != postcode:
            continue
        if normalized(props.get("strasse")) != normalized(street) or normalized(props.get("hnr")) != normalized(number):
            continue
        try:
            if geom.get("type") != "Point":
                continue
            lng, lat = map(float, geom["coordinates"])
            if 46.3 <= lat <= 49.1 and 9.4 <= lng <= 17.2:
                matches.add((lat, lng))
        except (KeyError, ValueError, TypeError):
            continue
    return list(next(iter(matches))) if len(matches) == 1 else None


def resolve_points(parts: tuple[str, str, list[str]]) -> list[list[float]]:
    postcode, street, numbers = parts
    points = []
    with httpx.Client(timeout=8.0, headers={"User-Agent": "HausCheckPro address map"}) as client:
        for number in numbers:
            for term in (f"{postcode} {street} {number}", f"{street} {number}"):
                response = client.get(BEV, params={"term": term})
                response.raise_for_status()
                features = (response.json().get("data") or {}).get("features") or []
                point = exact_point(features, postcode, street, number)
                if point:
                    if point not in points:
                        points.append(point)
                    break
    return points


def cached_points(parts: tuple[str, str, list[str]]) -> list[list[float]]:
    key = json.dumps(parts, ensure_ascii=False)
    with connect() as db:
        row = db.execute("SELECT points, expires FROM house_map_geocode WHERE address = ?", (key,)).fetchone()
    if row and row["expires"] > time.time():
        return json.loads(row["points"])
    try:
        points = resolve_points(parts)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError, ImportError):
        # A temporary provider error must not discard a previously verified point.
        if row and (points := json.loads(row["points"])):
            return points
        raise HTTPException(503, "Adressregister vorübergehend nicht erreichbar") from None
    ttl = 180 * 86400 if len(points) == len(parts[2]) else 3600
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO house_map_geocode VALUES (?, ?, ?)",
                   (key, json.dumps(points), int(time.time()) + ttl))
    return points


def researched_point(house_id: str, address: str) -> list[float] | None:
    """Reuse a saved analysis point only if it matches the current exact address."""
    from app.analysis_package import load_analysis

    analysis = load_analysis(house_id) or {}
    location = analysis.get("location_assessment") or {}
    if not isinstance(location, dict) or location.get("location_status") != "exact":
        return None
    checked_address = location.get("exact_address") or location.get("address")
    if normalized(checked_address) != normalized(address):
        return None
    try:
        coords = location["coordinates"]
        lat, lng = float(coords["lat"]), float(coords.get("lon", coords.get("lng")))
    except (AttributeError, KeyError, ValueError, TypeError):
        return None
    return [lat, lng] if 46.3 <= lat <= 49.1 and 9.4 <= lng <= 17.2 else None


def map_item(house: dict) -> dict:
    location = researched_location(house)
    price = value_float(house, "price_eur")
    if price is None or not 0 < price < 1e12:
        price = None
    score = house_score_result(house)
    cover = effective_local_cover(house) if location["exact_address"] else None
    return {
        "id": house["id"], "title": house.get("title") or "Hausakte",
        "address": location["exact_address"], "location": location["approximate_area"] or house.get("location_text"),
        "price": price, "price_text": format_eur(price, "Preis auf Anfrage"),
        "area": value_float(house, "living_area_m2"), "score": score["score"],
        "provisional": score["source"] != "ai", "cover_media_id": cover["id"] if cover else None,
    }


def register_house_map(app: FastAPI) -> None:
    with connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS house_map_geocode (address TEXT PRIMARY KEY, points TEXT NOT NULL, expires INTEGER NOT NULL)")
    app.mount("/map-assets", StaticFiles(directory=ASSETS), name="house_map_assets")

    @app.get("/map", response_class=HTMLResponse)
    def house_map() -> HTMLResponse:
        records = [map_item(h) for h in list_houses() if h.get("status") != "rejected"]
        data = json.dumps(records, ensure_ascii=True).replace("<", "\\u003c")
        fallback = "".join(
            f'<li><a href="houses/{quote(str(h["id"]), safe="")}">{esc(h["title"])}</a> · {esc(h["price_text"])}</li>'
            for h in records
        )
        body = f"""
        <link rel="stylesheet" href="map-assets/vendor/leaflet.css">
        <link rel="stylesheet" href="map-assets/house-map.css?v=0.17.21">
        <div class="page-heading">
          <div><h1>Hauskarte</h1><p>Bestätigte Standorte und Angebotspreise im Überblick.</p></div>
          <div class="page-actions"><a class="button secondary" href="./">{icon('back')} Hausakten</a></div>
        </div>
        <section class="card hc-map-card" aria-label="Kartenübersicht">
          <div class="hc-map-controls">
            <label for="hc-max-price">Bis € <input id="hc-max-price" type="number" inputmode="numeric" min="0" placeholder="Alle Preise"></label>
            <button type="button" class="button secondary" id="hc-map-fit">Alle Pins zeigen</button>
          </div>
          <p id="hc-map-status" class="muted" role="status">Die Standortliste wird geladen …</p>
          <div id="hc-house-map" aria-label="Interaktive Karte der Häuser"></div>
        </section>
        <section class="card hc-map-list-card" aria-labelledby="hc-list-title">
          <h2 id="hc-list-title">Hausakten zur Karte</h2>
          <div id="hc-map-with" class="hc-map-list"></div>
          <details id="hc-map-without"><summary>Hausakten ohne Kartenpunkt</summary>
            <div class="hc-map-list" id="hc-map-missing"></div>
          </details>
          <noscript><ul>{fallback}</ul></noscript>
        </section>
        <script type="application/json" id="hc-map-data">{data}</script>
        <script defer src="map-assets/vendor/leaflet.js"></script>
        <script defer src="map-assets/house-map.js?v=0.17.21"></script>
        """
        response = modern_layout("Hauskarte", body)
        response.headers.update(PRIVATE)
        return response

    @app.get("/map/point/{house_id}")
    def house_map_point(house_id: str) -> JSONResponse:
        house = get_house(house_id)
        if not house or house.get("status") == "rejected":
            raise HTTPException(404)
        address = researched_location(house)["exact_address"]
        parts = address_parts(address, house.get("location_text") or "") if address else None
        # Multiple official house numbers deserve their own markers.
        saved = researched_point(house_id, address) if address and (not parts or len(parts[2]) == 1) else None
        points = [saved] if saved else cached_points(parts) if parts else []
        return JSONResponse({"points": points}, headers=PRIVATE)
