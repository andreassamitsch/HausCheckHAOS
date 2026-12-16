"""Authenticated title-image selection for trusted HausCheck automation."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from app.chatgpt_api import check_api_auth, image_as_jpeg_base64, local_media_path
from app.house_merge import _selected_image_items, effective_cover_item
from app.media_visibility import is_hidden
from app.storage import connect, get_house, get_media


class CoverChoice(BaseModel):
    media_id: str = Field(min_length=1, max_length=80)


def _active_house(house_id: str) -> dict:
    house = get_house(house_id)
    if not house or house.get("status") == "rejected":
        raise HTTPException(404, "Aktive Hausakte nicht gefunden")
    return house


def _cover_media(house_id: str, media_id: str) -> dict:
    media = get_media(media_id)
    if (not media or media.get("house_id") != house_id or media.get("kind") != "image"
            or media.get("download_status") != "downloaded" or not local_media_path(media)):
        raise HTTPException(404, "Kein geladenes Bild dieser Hausakte")
    if is_hidden(house_id, media):
        raise HTTPException(409, "Ausgeblendetes Bild zuerst wieder anzeigen")
    return media


def cover_status(house: dict) -> dict:
    items = _selected_image_items(house["id"])
    current = effective_cover_item(house, items)
    return {
        "house_id": house["id"],
        "active_media_id": current["id"] if current else None,
        "saved_media_id": house.get("preview_media_id"),
        "images": [{"media_id": item["id"], "width": item.get("width"), "height": item.get("height")}
                   for item in items],
    }


def register_cover_api(app: FastAPI) -> None:
    prefix = "/api/chatgpt/houses/{house_id}/cover"

    @app.get(prefix)
    def get_cover(request: Request, house_id: str) -> dict:
        check_api_auth(request)
        return cover_status(_active_house(house_id))

    @app.get(prefix + "/preview/{media_id}")
    def cover_preview(request: Request, house_id: str, media_id: str) -> dict:
        check_api_auth(request)
        _active_house(house_id)
        media = _cover_media(house_id, media_id)
        path = local_media_path(media)
        if not path:
            raise HTTPException(404, "Bilddatei fehlt")
        try:
            data, mime = image_as_jpeg_base64(path, max_size=256)
        except (OSError, ValueError):
            raise HTTPException(422, "Bildvorschau nicht lesbar") from None
        if len(data) > 40000:
            raise HTTPException(422, "Keine kleine Vorschau verfügbar")
        return {"media_id": media_id, "data": data, "mime_type": mime}

    @app.put(prefix)
    def choose_cover(request: Request, house_id: str, choice: CoverChoice) -> dict:
        check_api_auth(request)
        _active_house(house_id)
        _cover_media(house_id, choice.media_id)
        with connect() as db:
            changed = db.execute(
                """UPDATE houses SET preview_media_id = ? WHERE id = ?
                   AND COALESCE(preview_media_id, '') = ''
                   AND COALESCE(status, '') <> 'rejected'
                   AND EXISTS (SELECT 1 FROM media_assets WHERE house_id = houses.id AND id = ?
                               AND kind = 'image' AND download_status = 'downloaded')""",
                (choice.media_id, house_id, choice.media_id),
            ).rowcount
        if not changed:
            raise HTTPException(409, "Titelbild bereits gewählt oder Bild nicht mehr verfügbar")
        return cover_status(_active_house(house_id))
