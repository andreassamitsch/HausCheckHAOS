"""Narrow, authenticated maintenance tools for duplicate properties and media backlogs.

All destructive-looking actions are explicit, separately callable and logged.
Archives are reversible; merging saves the entire sqlite DB and source files
before invoking the existing, source-aware house_merge implementation.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from io import BytesIO
from PIL import Image, ImageChops, ImageStat
from typing import Any
from urllib.parse import urlsplit, unquote

import httpx

from fastapi import FastAPI, HTTPException, Request

from app.chatgpt_api import check_api_auth
from app.storage import (
    DATA_DIR, PROJECTS_DIR, connect, get_house, list_houses, list_media,
    list_sources, now_iso, update_media, find_media_by_hash, project_dir,
)


PREFIX = "/api/chatgpt/maintenance"


def _must_exist(house_id: str) -> dict[str, Any]:
    house = get_house(house_id)
    if not house:
        raise HTTPException(404, "Hausakte nicht gefunden")
    return house


def image_family_key(url: str) -> str:
    """Identify thumbnail, preview and full-size variants of the same portal photo.

    The exact numerical photo identifier AND directory must match. This does
    not coalesce merely similar rooms or different listing/source IDs.
    """
    parsed = urlsplit(str(url or "").strip())
    if parsed.hostname != "cache.willhaben.at":
        return str(url or "").strip()
    path = parsed.path
    stem = Path(path).stem
    stem = re.sub(r"_(?:thumb|hoved)$", "", stem, flags=re.IGNORECASE)
    return f"{parsed.hostname}{str(Path(path).parent)}/{stem}"


def _variant_priority(url: str) -> int:
    stem = Path(urlsplit(str(url or "")).path).stem.lower()
    if stem.endswith("_thumb"):
        return 2
    if stem.endswith("_hoved"):
        return 1
    return 0


def _normalized_title(value: object) -> str:
    title = str(value or "").strip().casefold().strip('"“”')
    title = re.sub(r",\s*[\d.,]+\s*m²\s*,\s*€.*$", "", title)
    return title.strip().strip('"“”')


def media_audit(house_id: str) -> dict[str, Any]:
    house = _must_exist(house_id)
    items = list_media(house_id)
    counts = dict(Counter(str(x.get("download_status") or "unknown") for x in items))
    by_kind = dict(Counter(str(x.get("kind") or "unknown") for x in items))
    downloaded_urls = {str(x.get("original_url") or "").strip() for x in items
                       if x.get("download_status") == "downloaded"}
    pending = [x for x in items if x.get("download_status") == "pending"]
    failed = [x for x in items if x.get("download_status") == "failed"]
    downloaded_family_keys = {image_family_key(x) for x in downloaded_urls}
    duplicate_pending = sum(bool(x.get("original_url")) and
                            image_family_key(str(x.get("original_url"))) in downloaded_family_keys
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
    good_urls = {image_family_key(str(x.get("original_url") or "")) for x in items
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
        elif image_family_key(url) in good_urls:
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
    exact_title = _normalized_title(target.get("title")) == _normalized_title(source.get("title"))
    return {"title_equal": exact_title, "same_fields": same,
            "shared_image_hashes": shared_image_hashes}


def _verified_photo_candidates(house_id: str, items: list[dict[str, Any]]) -> list[tuple[str, str, Image.Image]]:
    """Read only downloaded, visible, local gallery assets. No hash writes.

    This is a conservative *candidate* detector, not an original-photo classifier.
    A caller still must explicitly confirm that two selected pairs depict the same
    actual sale object, not shared floor plans, stock photography or renders.
    """
    from app.immoscout_support import _dhash
    from app.media_visibility import visible_images
    images = [i for i in items if i.get("kind") == "image"
              and i.get("download_status") == "downloaded" and i.get("local_path")]
    if not images:
        return []
    out = []
    for i in visible_images(house_id, images)[:100]:
        path = Path(str(i["local_path"]))
        label = unquote(str(i.get("original_url") or "") + " " + path.name).casefold()
        if re.search(r"chatgpt|musterbild|symbolbild|visualisier|rendering|grundriss|floor.?plan|expose", label):
            continue
        try:
            path.resolve().relative_to((PROJECTS_DIR / house_id).resolve())
            if not path.is_file() or path.stat().st_size > 30_000_000:
                continue
            raw = path.read_bytes()
            with Image.open(BytesIO(raw)) as im:
                if min(im.size) < 400 or im.width * im.height > 30_000_000:
                    continue
                thumb = im.convert("RGB").resize((32, 32), Image.Resampling.LANCZOS)
            fingerprint = _dhash(raw)
            if fingerprint:
                out.append((str(i["id"]), fingerprint, thumb))
        except (OSError, ValueError, TypeError, KeyError, Image.DecompressionBombError):
            continue
    return out


def _photo_distance(left: tuple, right: tuple) -> tuple[int, float]:
    from app.immoscout_support import _hash_distance
    d = _hash_distance(left[1], right[1])
    if d > 8:
        return d, 255.0
    mean = sum(ImageStat.Stat(ImageChops.difference(left[2], right[2])).mean) / 3
    return d, mean


def _similar_photo_pairs(target_id: str, source_id: str,
                         target_items: list[dict], source_items: list[dict]) -> list[dict[str, Any]]:
    """One-to-one, distinct motifs, with a second pixel-distance corroboration."""
    left = _verified_photo_candidates(target_id, target_items)
    right = _verified_photo_candidates(source_id, source_items)
    matches = []
    for a in left:
        for b in right:
            d, mean = _photo_distance(a, b)
            if d <= 4 and mean <= 14:
                matches.append((d, mean, a, b))
    distinct = []
    for d, mean, a, b in sorted(matches, key=lambda x: (x[0], x[1], x[2][0], x[3][0])):
        if any(a[0] == old_a[0] or b[0] == old_b[0]
               or _photo_distance(a, old_a)[0] <= 8 or _photo_distance(b, old_b)[0] <= 8
               for _, _, old_a, old_b in distinct):
            continue
        distinct.append((d, mean, a, b))
    return [{"target_media_id": a[0], "source_media_id": b[0],
             "hash_distance": d, "pixel_distance": round(mean, 2)}
            for d, mean, a, b in distinct]


def _explicit_photo_evidence(match: dict, pairs: Any) -> bool:
    if not isinstance(pairs, list) or not 2 <= len(pairs) <= 100:
        return False
    try:
        selected = {(str(p["target_media_id"]), str(p["source_media_id"])) for p in pairs}
    except (TypeError, KeyError):
        return False
    allowed = {(p["target_media_id"], p["source_media_id"])
               for p in match["similar_photo_pairs"]}
    return len(selected) == len(pairs) and selected <= allowed


def _address_key(house: dict) -> str:
    return " ".join(str(house.get("exact_address") or "").casefold().split())


def _whole_property_area_supported(target: dict, source: dict) -> bool:
    """Narrowly corroborate 135 main + 43 guest = 178 total from listing text.

    Never accept a generic assertion, a different purchase scope, or arbitrary
    approximate areas. Missing/ambiguous wording stays a manual inspection case.
    """
    try:
        smaller, larger = sorted((float(target["living_area_m2"]), float(source["living_area_m2"])))
    except (TypeError, KeyError, ValueError):
        return False
    if smaller <= 0 or larger <= smaller:
        return False
    for house in (target, source):
        for listing in list_sources(str(house["id"])):
            description = str(listing.get("description") or "")
            # Bound context to two explicit scope markers; do not treat unrelated
            # ground, basement or ancillary area as residential area.
            main = re.search(r"haupthaus.{0,350}?(?:wohnnutzfläche|wohnfläche)\s*(?:von\s*)?(?:ca\.\s*|rund\s*)?(\d+(?:[,.]\d+)?)\s*m[²2]", description, re.I | re.S)
            if not main:
                continue
            guest = re.search(r"gästehaus.{0,250}?(?:gesamtwohnnutzfläche|wohnnutzfläche|wohnfläche)\s*(?:von\s*)?(?:ca\.\s*|rund\s*)?(\d+(?:[,.]\d+)?)\s*m[²2]", description[main.end():], re.I | re.S)
            if not guest:
                continue
            main_area, guest_area = (float(m.group(1).replace(",", ".")) for m in (main, guest))
            if abs(main_area - smaller) <= 0.05 and guest_area > 0 and abs(main_area + guest_area - larger) <= 0.05:
                return True
    return False


def merge_preview(target_id: str, source_id: str) -> dict[str, Any]:
    target = _must_exist(target_id)
    source = _must_exist(source_id)
    if target_id == source_id:
        raise HTTPException(422, "Identische Hausakten")
    target_items, source_items = list_media(target_id), list_media(source_id)
    target_hashes = {str(i.get("content_hash")) for i in target_items
                     if i.get("content_hash") and i.get("kind") == "image"
                     and i.get("download_status") == "downloaded"}
    source_hashes = {str(i.get("content_hash")) for i in source_items
                     if i.get("content_hash") and i.get("kind") == "image"
                     and i.get("download_status") == "downloaded"}
    shared = len(target_hashes.intersection(source_hashes))
    report = _match_report(target, source, shared)
    target_address, source_address = _address_key(target), _address_key(source)
    report["exact_address_equal"] = bool(target_address and source_address and target_address == source_address)
    report["exact_address_conflict"] = bool(target_address and source_address and target_address != source_address)
    report["similar_photo_pairs"] = _similar_photo_pairs(target_id, source_id, target_items, source_items)
    report["whole_property_area_supported"] = bool(
        report["exact_address_equal"] and report["title_equal"] and report["same_fields"]["price_eur"]
        and report["same_fields"]["plot_area_m2"] and not report["same_fields"]["living_area_m2"]
        and len(report["similar_photo_pairs"]) >= 2 and _whole_property_area_supported(target, source)
    )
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
                  confirmed_evidence: str | None = None,
                  original_photo_pairs: Any = None,
                  verified_sale_scope: str | None = None) -> dict[str, Any]:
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
    # The additional path cannot rely on a boolean assertion alone: it needs
    # two distinct visible original-photo pairs, the same recorded exact address,
    # equal land area, and either equal living area or a documented same-sale
    # scope explanation corroborated by the *same* title, price and land area.
    # This covers the common main-house vs total-including-guest-house discrepancy.
    scope_agrees = same_fields["living_area_m2"] or (
        match["whole_property_area_supported"]
        and isinstance(verified_sale_scope, str) and 30 <= len(verified_sale_scope.strip()) <= 500
    )
    photo_verified = (
        confirmed_evidence == "same_address_and_photo_verified"
        and match["exact_address_equal"] and same_fields["plot_area_m2"]
        and scope_agrees and _explicit_photo_evidence(match, original_photo_pairs)
    )
    if match["exact_address_conflict"] or not (auto_verified or manual_verified or photo_verified):
        raise HTTPException(409, {"reason": "Objektidentität unzureichend belegt",
                                  "audit": facts})
    if photo_verified:
        match["verified_original_photo_pairs"] = original_photo_pairs
        match["verified_sale_scope"] = verified_sale_scope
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



async def repair_pending_variant_groups(house_id: str, limit: int = 20) -> dict[str, Any]:
    """Download one useful copy of each outstanding Willhaben photo.

    Historically each photo was inserted three times (_thumb/_hoved/full).
    Work on *photo families*, not rows. Prefer original, then preview, then
    thumbnail on a genuine HTTP or image-format failure. Bounded by groups.
    """
    from app.main import USER_AGENT, safe_filename_from_url, image_meta, is_too_small_for_gallery
    _must_exist(house_id)
    all_items = list_media(house_id)
    downloaded_families = {
        image_family_key(str(x.get("original_url") or "")) for x in all_items
        if x.get("download_status") == "downloaded" and x.get("local_path")
    }
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in all_items:
        if x.get("download_status") != "pending" or x.get("kind") != "image":
            continue
        url = str(x.get("original_url") or "").strip()
        if urlsplit(url).hostname == "cache.willhaben.at":
            groups[image_family_key(url)].append(x)
    limits = max(1, min(int(limit), 30))
    attempted = downloaded = reused = failed = variants_skipped = 0
    target_dir = project_dir(house_id) / "images"
    target_dir.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(
        timeout=20, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        for family, group in list(groups.items())[:limits]:
            if family in downloaded_families:
                for x in group:
                    update_media(x["id"], {"download_status": "skipped",
                        "download_error": "Identische Fotofamilie bereits lokal vorhanden."})
                    variants_skipped += 1
                continue
            success = False
            sorted_group = sorted(group, key=lambda x: _variant_priority(x.get("original_url")))
            for x in sorted_group:
                url = str(x["original_url"])
                attempted += 1
                try:
                    response = await client.get(url)
                    response.raise_for_status()
                    content = response.content
                    if len(content) > 16000000:
                        raise ValueError("Bilddatei über 16 MB")
                    meta = image_meta(content)
                    if not meta.get("width") or not meta.get("height"):
                        raise ValueError("Kein lesbares Bild")
                    if is_too_small_for_gallery(meta.get("width"), meta.get("height")):
                        update_media(x["id"], {**meta, "download_status": "skipped",
                            "download_error": "Vorschau zu klein für Analyse."})
                        continue
                    duplicate = find_media_by_hash(house_id, "image", str(meta["content_hash"]))
                    if duplicate:
                        update_media(x["id"], {**meta, "download_status": "skipped",
                            "download_error": "Bild bereits lokal über anderen Eintrag vorhanden."})
                        reused += 1
                    else:
                        dest = target_dir / (x["id"] + "_" + safe_filename_from_url(url, "image.jpg"))
                        dest.write_bytes(content)
                        update_media(x["id"], {**meta,
                            "local_path": str(dest),
                            "mime_type": response.headers.get("content-type", "image/jpeg"),
                            "download_status": "downloaded", "download_error": None})
                        downloaded += 1
                    success = True
                    downloaded_families.add(family)
                    break
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    update_media(x["id"], {"download_status": "failed",
                        "download_error": str(exc)[:400]})
                    failed += 1
            if success:
                for x in sorted_group:
                    if x["id"] == sorted_group[0]["id"] and len(sorted_group) == 1:
                        continue
                    # Keep downloaded and failed rows as recorded; only untouched
                    # pending alternatives can safely be marked redundant.
                    current = next((i for i in list_media(house_id) if i["id"] == x["id"]), {})
                    if current.get("download_status") == "pending":
                        update_media(x["id"], {"download_status": "skipped",
                            "download_error": "Andere Auflösung derselben Fotofamilie vorhanden."})
                        variants_skipped += 1
    return {
        "house_id": house_id, "photo_families_processed": min(len(groups), limits),
        "download_attempts": attempted, "images_downloaded": downloaded,
        "already_present": reused, "failed_attempts": failed,
        "variants_skipped": variants_skipped,
        "after": media_audit(house_id),
    }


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

    @app.post(PREFIX + "/media/{house_id}/repair-variants")
    async def repair_variants(request: Request, house_id: str, limit: int = 20):
        check_api_auth(request)
        return await repair_pending_variant_groups(house_id, limit=limit)

    @app.post(PREFIX + "/merge/{target_id}/{source_id}")
    async def merge(request: Request, target_id: str, source_id: str,
                    data: dict[str, Any] | None = None):
        check_api_auth(request)
        return merge_checked(target_id, source_id, (data or {}).get("confirmed_evidence"),
                             (data or {}).get("original_photo_pairs"),
                             (data or {}).get("verified_sale_scope"))

    @app.post(PREFIX + "/archive/{house_id}")
    async def archive(request: Request, house_id: str, data: dict[str, Any]):
        check_api_auth(request)
        return archive_stale(house_id, str(data.get("reason") or ""))
