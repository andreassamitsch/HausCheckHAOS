"""Authenticated, bounded local transport for the existing analysis packages.

No public port or GitHub data export is needed. The existing API token is
mandatory even when the caller reaches this service through HA-MCP ingress.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from PIL import Image, ImageOps

from app import analysis_package as package
from app.analysis_request_guard import load_latest_request, save_latest_request, force_new_analysis_request
from app.chatgpt_api import check_api_auth
from app.pipeline_status import get_pipeline_status, set_pipeline_stage
from app.storage import get_house, list_houses, project_dir

PREFIX = "/api/chatgpt/analysis"
CHUNK_BYTES = 12000
TEXT_CHARS = 4000
INACTIVE = {"rejected", "archived", "deleted"}


def _house(house_id: str) -> dict[str, Any]:
    house = get_house(house_id)
    if not house or house.get("status") in INACTIVE:
        raise HTTPException(404, "Aktive Hausakte nicht gefunden")
    return house


def _latest(house_id: str) -> dict[str, Any]:
    request = load_latest_request(house_id) or {}
    if not request.get("analysis_request_id"):
        raise HTTPException(409, "Kein Analyseauftrag vorhanden; zuerst lokal vorbereiten")
    return request


def _package_path(house_id: str, request_id: str) -> Path:
    root = project_dir(house_id) / "exports"
    for path in sorted(root.glob("hauscheck_export_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with zipfile.ZipFile(path) as archive:
                metadata = json.loads(archive.read("analysis_request.json"))
            if metadata.get("house_id") == house_id and metadata.get("analysis_request_id") == request_id:
                return path
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue
    raise HTTPException(409, "Lokales Paket fehlt oder gehört zu einem anderen Auftrag")


def _current_package(house_id: str, request_id: str) -> Path:
    _house(house_id)
    request = _latest(house_id)
    if request["analysis_request_id"] != request_id:
        raise HTTPException(409, "Auftrag ist nicht mehr aktuell oder eine neuere Fassung wartet")
    return _package_path(house_id, request_id)


def _members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    return [entry for entry in archive.infolist() if not entry.is_dir()]


def _snapshot(archive: zipfile.ZipFile) -> str:
    # Ignore ZIP timestamps; bind the result to the exact member bytes.
    manifest = [(x.filename, x.file_size, x.CRC) for x in _members(archive)]
    return hashlib.sha256(json.dumps(manifest, separators=(",", ":")).encode()).hexdigest()


def _member(archive: zipfile.ZipFile, index: int) -> zipfile.ZipInfo:
    entries = _members(archive)
    if index < 0 or index >= len(entries):
        raise HTTPException(404, "Datei nicht gefunden")
    return entries[index]


def _check_snapshot(archive: zipfile.ZipFile, expected: str) -> None:
    if _snapshot(archive) != expected:
        raise HTTPException(409, "Analysepaket wurde geändert; erneut abrufen")


def pending(offset: int = 0, limit: int = 20) -> dict[str, Any]:
    items = []
    for house in list_houses():
        if house.get("status") in INACTIVE:
            continue
        # Keep sold house files intact, but do not spend a new expensive
        # purchase analysis on a listing explicitly renamed as sold.
        title = str(house.get("title") or "").strip().rstrip("!").strip().casefold()
        if title in {"erfolgreich verkauft", "bereits verkauft", "verkauft"}:
            continue
        house_id = str(house["id"])
        status = get_pipeline_status(house_id)
        if status.get("analysis_current"):
            continue
        request = load_latest_request(house_id) or {}
        items.append({
            "house_id": house_id, "title": str(house.get("title") or "")[:300],
            "price_eur": house.get("price_eur"),
            "analysis_request_id": request.get("analysis_request_id"),
            "stage": status.get("stage"), "media_pending": status.get("pending_count", 0),
            "deferred": bool(request.get("refresh_after_current")),
        })
    page = items[offset:offset+limit]
    return {"items": page, "total": len(items), "next_offset": offset+limit if offset+limit < len(items) else None}


def prepare_local(house_id: str, force: bool = False) -> dict[str, Any]:
    """Use the final, existing PDF/image exporter and request-id guard."""
    _house(house_id)
    before = load_latest_request(house_id) or {}
    if force:
        # Explicit requests must never silently reuse the existing analysis.
        from app.analysis_request_guard import create_analysis_zip_with_request
        with force_new_analysis_request():
            create_analysis_zip_with_request(house_id)
    else:
        package.create_analysis_zip(house_id)
    request = _latest(house_id)
    if force and request["analysis_request_id"] == before.get("analysis_request_id"):
        raise HTTPException(409, "Neuer Analyseauftrag konnte nicht erzeugt werden")
    old = package.load_analysis(house_id) or {}
    previous_id = str(before.get("analysis_request_id") or "")
    current_id = str(request["analysis_request_id"])
    if not force and previous_id and previous_id != current_id and old.get("analysis_request_id") != previous_id:
        # A newer source snapshot arrived while the previous job is in flight.
        # The request guard has preserved that ZIP. Complete it first.
        try:
            _package_path(house_id, previous_id)
        except HTTPException:
            pass  # The old request has no usable package; proceed with the new one.
        else:
            deferred = dict(before)
            deferred["refresh_after_current"] = True
            deferred["deferred_content_fingerprint"] = request.get("content_fingerprint")
            save_latest_request(house_id, deferred)
            set_pipeline_stage(
                house_id, "waiting_analysis", "pending",
                "Aktive Analyse bleibt gültig; neue Änderungen werden nach ihrem Import geprüft.",
            )
            return deferred
    if old.get("analysis_request_id") == current_id:
        set_pipeline_stage(house_id, "completed", "ok", "Unveränderter Inhalt bereits analysiert.")
    else:
        set_pipeline_stage(house_id, "waiting_analysis", "pending", "Lokales Analysepaket für HA-MCP bereit.")
    return request


def get_manifest(house_id: str, request_id: str, offset: int = 0, limit: int = 40) -> dict[str, Any]:
    path = _current_package(house_id, request_id)
    with zipfile.ZipFile(path) as archive:
        entries = _members(archive)
        files = [{"index": i, "name": item.filename, "size": item.file_size}
                 for i, item in enumerate(entries) if offset <= i < offset+limit]
        return {"house_id": house_id, "analysis_request_id": request_id,
                "snapshot": _snapshot(archive), "files": files, "total": len(entries),
                "next_offset": offset+limit if offset+limit < len(entries) else None}


def get_file(house_id: str, request_id: str, snapshot: str, index: int, offset: int = 0,
             encoding: str = "base64") -> dict[str, Any]:
    path = _current_package(house_id, request_id)
    with zipfile.ZipFile(path) as archive:
        _check_snapshot(archive, snapshot)
        entry = _member(archive, index)
        if encoding == "text":
            if not entry.filename.lower().endswith((".txt", ".json", ".md")):
                raise HTTPException(400, "Nur Textdateien unterstützen encoding=text")
            raw = archive.read(entry).decode("utf-8")
            part = raw[offset:offset+TEXT_CHARS]
            end = min(offset+TEXT_CHARS, len(raw))
            return {"name": entry.filename, "text": part, "offset": offset,
                    "total": len(raw), "next_offset": end if end < len(raw) else None}
        if encoding != "base64":
            raise HTTPException(400, "Unbekannte Kodierung")
        if offset > entry.file_size:
            raise HTTPException(416, "Offset außerhalb der Datei")
        with archive.open(entry) as stream:
            stream.seek(offset)
            raw = stream.read(CHUNK_BYTES)
        end = offset+len(raw)
        return {"name": entry.filename, "data": base64.b64encode(raw).decode("ascii"),
                "offset": offset, "total": entry.file_size,
                "next_offset": end if end < entry.file_size else None}


def get_preview(house_id: str, request_id: str, snapshot: str, index: int) -> dict[str, Any]:
    """Small valid JPEG for a quick visual pass; full-resolution chunks remain available."""
    path = _current_package(house_id, request_id)
    with zipfile.ZipFile(path) as archive:
        _check_snapshot(archive, snapshot)
        entry = _member(archive, index)
        if not entry.filename.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            raise HTTPException(400, "Keine Bilddatei")
        with Image.open(io.BytesIO(archive.read(entry))) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            for size in (640, 480, 360, 240, 160):
                image.thumbnail((size, size))
                for quality in (78, 60, 42):
                    buffer = io.BytesIO()
                    image.save(buffer, "JPEG", quality=quality, optimize=True)
                    data = buffer.getvalue()
                    if len(data) <= 24000:
                        return {"name": entry.filename, "mime_type": "image/jpeg",
                                "width": image.width, "height": image.height,
                                "data": base64.b64encode(data).decode("ascii")}
    raise HTTPException(422, "Vorschau konnte nicht erzeugt werden")


def submit(house_id: str, request_id: str, snapshot: str, data: dict[str, Any]) -> dict[str, Any]:
    path = _current_package(house_id, request_id)
    with zipfile.ZipFile(path) as archive:
        _check_snapshot(archive, snapshot)
    if data.get("house_id") != house_id or data.get("analysis_request_id") != request_id:
        raise HTTPException(422, "Haus- oder Auftragskennung stimmt nicht überein")
    score = data.get("new_score")
    if type(score) is not int or not 0 <= score <= 100:
        raise HTTPException(422, "new_score muss eine ganze Zahl zwischen 0 und 100 sein")
    if data.get("confidence") not in {"niedrig", "mittel", "hoch"}:
        raise HTTPException(422, "Ungültige Sicherheit")
    for key in ("summary", "recommendation", "analysis_date"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise HTTPException(422, key + " fehlt")
    try:
        datetime.fromisoformat(data["analysis_date"].replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, "Ungültiger Analysezeitpunkt")
    if len(json.dumps(data, ensure_ascii=False).encode()) > 128000:
        raise HTTPException(413, "Analyseergebnis zu groß")
    previous = package.load_analysis(house_id) or {}
    if previous.get("analysis_request_id") == request_id:
        return {"house_id": house_id, "analysis_request_id": request_id,
                "saved": False, "already_completed": True}
    # Recheck the latest request immediately before writing. No await in this
    # critical section; the existing pipeline wrapper marks the result completed.
    _current_package(house_id, request_id)
    data = dict(data, source="ha_mcp_direct", transport_snapshot=snapshot)
    package.save_analysis(house_id, data)
    result = {"house_id": house_id, "analysis_request_id": request_id, "saved": True,
              "new_score": score}
    latest = load_latest_request(house_id) or {}
    if latest.get("analysis_request_id") == request_id and latest.get("refresh_after_current"):
        try:
            next_request = prepare_local(house_id)
            result["deferred_requeued"] = next_request.get("analysis_request_id") != request_id
        except Exception as exc:
            # The imported result remains valid even when follow-up preparation fails.
            result["deferred_error"] = str(exc)[:300]
    return result


def register_direct_analysis(app: FastAPI) -> None:
    @app.get(PREFIX + "/health")
    async def health(request: Request):
        check_api_auth(request)
        return {"status": "ok", "protocol": 1, "chunk_bytes": CHUNK_BYTES}

    @app.get(PREFIX + "/pending")
    async def queue(request: Request, offset: int = 0, limit: int = 20):
        check_api_auth(request)
        return pending(max(0, offset), max(1, min(30, limit)))

    @app.post(PREFIX + "/{house_id}/prepare")
    async def prepare(request: Request, house_id: str, force: bool = False):
        check_api_auth(request)
        if force:
            return prepare_local(house_id, force=True)
        # Reuse an existing GitHub request for the pilot, never replace it.
        old = load_latest_request(house_id) or {}
        _house(house_id)
        if old.get("analysis_request_id"):
            _current_package(house_id, old["analysis_request_id"])
            return old
        # First local request only; never regenerate a running fallback.
        return prepare_local(house_id)

    @app.post(PREFIX + "/requeue")
    async def requeue(request: Request, data: dict[str, Any]):
        check_api_auth(request)
        ids = data.get("house_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 5 or any(not isinstance(i, str) or not i for i in ids):
            raise HTTPException(422, "house_ids muss 1 bis 5 Hausakten enthalten")
        items = []
        for house_id in dict.fromkeys(ids):
            try:
                new = prepare_local(house_id, force=True)
                items.append({"house_id": house_id, "analysis_request_id": new["analysis_request_id"], "queued": True})
            except Exception as exc:
                items.append({"house_id": house_id, "queued": False, "error": str(exc)[:300]})
        return {"items": items}

    @app.get(PREFIX + "/{house_id}/manifest")
    async def manifest(request: Request, house_id: str, request_id: str, offset: int = 0, limit: int = 40):
        check_api_auth(request)
        return get_manifest(house_id, request_id, max(0, offset), max(1, min(40, limit)))

    @app.get(PREFIX + "/{house_id}/file/{index}")
    async def file(request: Request, house_id: str, index: int, request_id: str, snapshot: str,
                   offset: int = 0, encoding: str = "base64"):
        check_api_auth(request)
        return get_file(house_id, request_id, snapshot, index, max(0, offset), encoding)

    @app.get(PREFIX + "/{house_id}/preview/{index}")
    async def preview(request: Request, house_id: str, index: int, request_id: str, snapshot: str):
        check_api_auth(request)
        return get_preview(house_id, request_id, snapshot, index)

    @app.post(PREFIX + "/{house_id}/result")
    async def result(request: Request, house_id: str, request_id: str, snapshot: str, data: dict[str, Any]):
        check_api_auth(request)
        return submit(house_id, request_id, snapshot, data)


def register_direct_retry_ui(app: FastAPI) -> None:
    """Override the final UI retry route, preserving GitHub mode otherwise."""
    from app.github_auto_export import _load_options, _truthy
    from fastapi.responses import RedirectResponse
    path = "/houses/{house_id}/analysis/retry"
    old = next((route for route in app.router.routes
                if getattr(route, "path", None) == path and "POST" in (getattr(route, "methods", None) or set())), None)
    if old is None:
        return
    original = old.endpoint
    app.router.routes[:] = [route for route in app.router.routes if not (
        getattr(route, "path", None) == path and "POST" in (getattr(route, "methods", None) or set()))]

    @app.post(path)
    async def retry_direct(house_id: str):
        if not _truthy(_load_options().get("direct_analysis_enabled"), False):
            return await original(house_id=house_id)
        prepare_local(house_id, force=True)
        return RedirectResponse(f"../{house_id}", status_code=303)
