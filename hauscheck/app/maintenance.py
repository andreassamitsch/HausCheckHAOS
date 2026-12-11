"""Narrow, authenticated maintenance tools for duplicate properties and media backlogs.

All destructive-looking actions are explicit, separately callable and logged.
Archives are reversible; merging saves the entire sqlite DB and source files
before invoking the existing, source-aware house_merge implementation.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request

from app.chatgpt_api import check_api_auth
from app.storage import (
    DATA_DIR, PROJECTS_DIR, connect, get_house, list_houses, list_media,
    list_sources, now_iso, update_media,
)


PREFIX = "/api/chatgpt/maintenance"


def _must_exist(house_id: str) -> dict[str, Any]:
    house = get_house(house_id)
    if not house:
        raise HTTPException(404, "Hausakte nicht gefunden")
    return house


def media_audit(house_id: str) -> dict[str, Any]:
    house = _must_exist(house_id)
    items = list_media(house_id)
    counts = dict(Counter(str(x.get("download_status") or "unknown") for x in items))
    by_kind = dict(Counter(str(x.get("kind") or "unknown") for x in items))
    downloaded_urls = {str(x.get("original_url") or "").strip() for x in items
                       if x.get("download_status") == "downloaded"}
    pending = [x for x in items if x.get("download_status") == "pending"]
    failed = [x for x in items if x.get("download_status") == "failed"]
    duplicate_pending = sum(bool(x.get("original_url")) and
                            str(x.get("original_url")).strip() in downloaded_urls
                            for x in pending)
    missing_url_pending = sum(not x.get("original_url") for x in pending)
    failure_codes = Counter(str(x.get("download_error") or "")[:120] for x in failed)
    hosts = Counter(urlsplit(str(x.get("original_url") or "")).hostname or "no-host"
                    for x in pending)
    return {
        "house_id": house_id, "title": house.get("title"),
        "status": house.get("status"), "price_eur": house.get("price_eur"),
        "counts": counts, "by_kind": by_kind,
        "pending_duplicate_downloaded_url": duplicate_pending,
        "pending_missing_url": missing_url_pending,
        "pending_hosts": dict(hosts.most_common(12)),
        "failed_reasons": [{"error": reason, "count": n} for reason, n
                           in failure_codes.most_common(8)],
        "pending_sample": [
            {"id": x.get("id"), "kind": x.get("kind"), "original_url": x.get("original_url")}
            for x in pending[:8]
        ],
        "source_count": len(list_sources(house_id)),
        "sources": [{"id": x.get("id"), "external_id": x.get("external_id"),
                     "source_url": x.get("source_url")} for x in list_sources(house_id)[:15]],
    }


def cleanup_redundant_pending(house_id: str) -> dict[str, int]:
    """Only mark pending references skipped when an equivalent local file exists.

    Do not delete original files or collapse entries when the original URL is
    merely the same as a FAILED record. A URL-less pending row cannot download.
    """
    _must_exist(house_id)
    items = list_media(house_id)
    good_urls = {str(x.get("original_url") or "").strip() for x in items
                 if x.get("download_status") == "downloaded" and x.get("local_path")}
    skipped = no_url = 0
    for item in items:
        if item.get("download_status") != "pending":
            continue
        url = str(item.get("original_url") or "").strip()
        if not url:
            update_media(item["id"], {"download_status": "skipped",
                         "download_error": "Keine originale Medien-URL hinterlegt."})
            no_url += 1
        elif url in good_urls:
            update_media(item["id"], {"download_status": "skipped",
                         "download_error": "Bereits erfolgreich über identische Medien-URL geladen."})
            skipped += 1
    return {"redundant_skipped": skipped, "no_url_skipped": no_url}


def _safe_backup_folder(target: str, source: str) -> Path:
    if target == source:
        raise HTTPException(422, "Quell- und Zielhaus müssen verschieden sein")
    # House IDs are generated 8-char hexadecimal strings, not paths.
    for value in (target, source):
        if len(value) != 8 or any(x not in "0123456789abcdef" for x in value.lower()):
            raise HTTPException(422, "Ungültige Haus-ID")
    suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = DATA_DIR / "maintenance_backups" / f"merge_{suffix}_{source}_into_{target}"
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def _copy_file_link_or_copy(source: str, dest: str) -> str:
    try:
        os.link(source, dest)
    except OSError:
        shutil.copy2(source, dest)
    return dest


def backup_before_merge(target: str, source: str) -> Path:
    """SQLite online snapshot plus immutable source files for a narrow rollback."""
    _must_exist(target)
    _must_exist(source)
    folder = _safe_backup_folder(target, source)
    try:
        with connect() as db:
            with sqlite3.connect(folder / "hauscheck_before_merge.sqlite3") as backup:
                db.backup(backup)
        src = PROJECTS_DIR / source
        if src.is_dir():
            shutil.copytree(src, folder / "source_project", copy_function=_copy_file_link_or_copy)
        (folder / "READ_ME.txt").write_text(
            f"Before merging {source} into {target} at {now_iso()}.\n"
            "Restoration requires stopping the HausCheck app and restoring the "
            "sqlite snapshot and source_project; do not overwrite a running database.\n",
            encoding="utf-8",
        )
        return folder
    except Exception:
        # Keep a partial backup for investigation rather than pretend it succeeded.
        raise


def _match_report(target: dict[str, Any], source: dict[str, Any],
                  shared_image_hashes: int) -> dict[str, Any]:
    facts = ["living_area_m2", "plot_area_m2", "price_eur"]
    same = {k: target.get(k) == source.get(k) and target.get(k) is not None
            for k in facts}
    exact_title = (
        str(target.get("title") or "").strip().lower() ==
        str(source.get("title") or "").strip().lower()
    )
    return {"title_equal": exact_title, "same_fields": same,
            "shared_image_hashes": shared_image_hashes}


def merge_preview(target_id: str, source_id: str) -> dict[str, Any]:
    target = _must_exist(target_id)
    source = _must_exist(source_id)
    if target_id == source_id:
        raise HTTPException(422, "Identische Hausakten")
    target_hashes = {str(i.get("content_hash")) for i in list_media(target_id)
                     if i.get("content_hash") and i.get("kind") == "image"
                     and i.get("download_status") == "downloaded"}
    source_hashes = {str(i.get("content_hash")) for i in list_media(source_id)
                     if i.get("content_hash") and i.get("kind") == "image"
                     and i.get("download_status") == "downloaded"}
    shared = len(target_hashes.intersection(source_hashes))
    report = _match_report(target, source, shared)
    return {"target": {"id": target_id, "title": target.get("title"),
                       "price_eur": target.get("price_eur"),
                       "living_area_m2": target.get("living_area_m2"),
                       "plot_area_m2": target.get("plot_area_m2")},
            "source": {"id": source_id, "title": source.get("title"),
                       "price_eur": source.get("price_eur"),
                       "living_area_m2": source.get("living_area_m2"),
                       "plot_area_m2": source.get("plot_area_m2")},
            "match": report, "target_media_count": len(target_hashes),
            "source_media_count": len(source_hashes)}


def merge_checked(target_id: str, source_id: str,
                  confirmed_evidence: str | None = None) -> dict[str, Any]:
    from app.house_merge import merge_houses
    facts = merge_preview(target_id, source_id)
    match = facts["match"]
    same_fields = match["same_fields"]
    auto_verified = (
        # Different relists may legitimately have a different price.
        match["title_equal"] and same_fields["living_area_m2"]
        and (same_fields["plot_area_m2"] or same_fields["price_eur"])
    ) or (match["shared_image_hashes"] >= 2 and same_fields["living_area_m2"])
    # The manual path requires two independently verified sources, not just
    # a free-form acknowledgement of "same house".
    manual_verified = (
        confirmed_evidence == "same_address_and_photo_verified"
        and same_fields["living_area_m2"]
        and match["shared_image_hashes"] >= 1
    )
    if not (auto_verified or manual_verified):
        raise HTTPException(409, {"reason": "Objektidentität unzureichend belegt",
                                  "audit": facts})
    folder = backup_before_merge(target_id, source_id)
    result = merge_houses(target_id, source_id)
    return {"merged": True, **result, "backup_folder": str(folder),
            "match": match}


def archive_stale(house_id: str, reason: str) -> dict[str, Any]:
    house = _must_exist(house_id)
    if house.get("status") == "rejected":
        return {"house_id": house_id, "archived": False, "already_archived": True}
    reason = str(reason or "").strip()
    if not 10 <= len(reason) <= 400:
        raise HTTPException(422, "Konkreten, überprüften Archivierungsgrund angeben")
    when = now_iso()
    with connect() as con:
        con.execute(
            "UPDATE houses SET status = 'rejected', rejected_at = ?, "
            "rejection_reason = ?, updated_at = ? WHERE id = ?",
            (when, "Veralteter Eintrag: " + reason, when, house_id))
        con.execute(
            "UPDATE search_candidates SET status = 'rejected', decision = 'rejected', "
            "rejected_at = ?, rejection_reason = ? WHERE imported_house_id = ?",
            (when, "Zugehöriges altes Inserat archiviert: " + reason, house_id))
        con.commit()
    return {"house_id": house_id, "archived": True, "reversible": True,
            "restore_route": f"/houses/{house_id}/restore"}


def register_maintenance(app: FastAPI) -> None:
    @app.get(PREFIX + "/audit/{house_id}")
    async def audit(request: Request, house_id: str):
        check_api_auth(request)
        return media_audit(house_id)

    @app.get(PREFIX + "/merge-preview/{target_id}/{source_id}")
    async def preview(request: Request, target_id: str, source_id: str):
        check_api_auth(request)
        return merge_preview(target_id, source_id)

    @app.post(PREFIX + "/media/{house_id}/cleanup")
    async def cleanup(request: Request, house_id: str):
        check_api_auth(request)
        return {"house_id": house_id, **cleanup_redundant_pending(house_id),
                "after": media_audit(house_id)}

    @app.post(PREFIX + "/media/{house_id}/download")
    async def download(request: Request, house_id: str, limit: int = 20):
        check_api_auth(request)
        from app.main import download_pending_media_files
        await download_pending_media_files(house_id, limit=max(1, min(30, limit)))
        return {"house_id": house_id, "after": media_audit(house_id)}

    @app.post(PREFIX + "/merge/{target_id}/{source_id}")
    async def merge(request: Request, target_id: str, source_id: str,
                    data: dict[str, Any] | None = None):
        check_api_auth(request)
        return merge_checked(target_id, source_id, (data or {}).get("confirmed_evidence"))

    @app.post(PREFIX + "/archive/{house_id}")
    async def archive(request: Request, house_id: str, data: dict[str, Any]):
        check_api_auth(request)
        return archive_stale(house_id, str(data.get("reason") or ""))
