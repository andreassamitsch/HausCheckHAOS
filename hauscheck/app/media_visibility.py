"""Reversible, per-house suppression of confirmed sample images."""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.parser import cover_photo_key
from app.storage import connect, get_house, list_media
from app.ui_helpers import esc


def image_key(item: dict) -> str:
    raw_url = str(item.get("original_url") or "").strip()
    url = cover_photo_key(raw_url)
    if url:
        parsed = urlsplit(raw_url)
        if parsed.hostname == "pictures.immobilienscout24.de":
            photo_id = parse_qs(parsed.query).get("id", [])
            if len(photo_id) == 1:
                return f"url:{parsed.hostname}{parsed.path}?id={photo_id[0]}"
        return "url:" + url
    if item.get("content_hash"):
        return "hash:" + str(item["content_hash"])
    return "id:" + str(item["id"])


def hidden_keys(house_id: str) -> set[str]:
    with connect() as db:
        return {row[0] for row in db.execute(
            "SELECT image_key FROM hidden_house_images WHERE house_id = ?", (house_id,)
        )}


def visible_images(house_id: str, items: list[dict]) -> list[dict]:
    hidden = hidden_keys(house_id)
    return [item for item in items if image_key(item) not in hidden] if hidden else items


def is_hidden(house_id: str, item: dict) -> bool:
    return image_key(item) in hidden_keys(house_id)


def _downloaded(house_id: str) -> list[dict]:
    return [m for m in list_media(house_id)
            if m.get("kind") == "image" and m.get("download_status") == "downloaded"]


def _state(house_id: str) -> dict:
    if not get_house(house_id):
        raise HTTPException(404, "Hausakte nicht gefunden")
    keys = hidden_keys(house_id)
    return {
        "house_id": house_id,
        "images": [{"media_id": m["id"], "hidden": image_key(m) in keys,
                    "source_name": "Galeriebild" if m.get("original_url") else "Manuell ergänzt"}
                   for m in _downloaded(house_id)],
    }


def set_hidden(house_id: str, media_ids: list[str], hide: bool) -> dict:
    if not 1 <= len(media_ids) <= 500:
        raise HTTPException(400, "Bitte ein bis 500 Bilder auswählen.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        house = db.execute("SELECT preview_media_id FROM houses WHERE id = ?", (house_id,)).fetchone()
        if house is None:
            raise HTTPException(404, "Hausakte nicht gefunden")
        rows = db.execute(
            "SELECT * FROM media_assets WHERE house_id = ? AND kind = 'image' AND download_status = 'downloaded'",
            (house_id,),
        ).fetchall()
        available = {row["id"]: image_key(dict(row)) for row in rows}
        if not set(media_ids) <= available.keys():
            raise HTTPException(422, "Mindestens ein Bild ist nicht mehr in dieser Hausakte vorhanden.")
        keys = {(house_id, available[m]) for m in media_ids}
        if hide:
            db.executemany("INSERT OR IGNORE INTO hidden_house_images (house_id, image_key) VALUES (?, ?)", keys)
            cover_id = house["preview_media_id"]
            if cover_id and (house_id, available.get(cover_id)) in keys:
                db.execute("UPDATE houses SET preview_media_id = NULL WHERE id = ?", (house_id,))
        else:
            db.executemany("DELETE FROM hidden_house_images WHERE house_id = ? AND image_key = ?", keys)
    return _state(house_id)


class VisibilitySelection(BaseModel):
    media_ids: list[str] = Field(min_length=1, max_length=500)
    hidden: bool


def register_media_visibility(app: FastAPI) -> None:
    from app.chatgpt_api import check_api_auth
    from app.modern_ui import modern_layout

    @app.get("/houses/{house_id}/media-visibility", response_class=HTMLResponse)
    def manage(house_id: str) -> HTMLResponse:
        state = _state(house_id)
        sections = []
        selection_css = (
            '<style>.hc-photo-choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));'
            'gap:10px;margin:12px 0}.hc-photo-choice{display:grid;gap:6px;cursor:pointer}'
            '.hc-photo-choice img{width:100%;aspect-ratio:4/3;object-fit:contain;background:#121c24}'
            '.hc-photo-choice input{width:auto;margin-right:5px}</style>'
        )
        for desired, group, title in (
            (True, False, "Ausgewählte ausblenden"), (False, True, "Ausgewählte wieder anzeigen")
        ):
            items = [m for m in state["images"] if m["hidden"] == group]
            if not items:
                continue
            tiles = "".join(
                f'<label class="hc-photo-choice"><img src="../../media/{esc(item["media_id"])}" '
                f'alt="" loading="lazy"><span><input type="checkbox" name="media_ids" '
                f'value="{esc(item["media_id"])}">Bild {index}</span></label>'
                for index, item in enumerate(items, 1)
            )
            state_value = "true" if desired else "false"
            heading = "Sichtbare Bilder" if desired else "Ausgeblendete Bilder"
            sections.append(
                f'<form class="card" method="post" action="media-visibility">'
                f'<input type="hidden" name="hidden" value="{state_value}">'
                f'<h2>{heading} ({len(items)})</h2><div class="hc-photo-choices">{tiles}</div>'
                f'<button type="submit">{title}</button></form>'
            )
        page = (
            f'{selection_css}<div class="page-heading"><div><h1>Bilder verwalten</h1>'
            f'<p>Musterbilder auswählen und ausblenden. Die Dateien bleiben erhalten und können hier wieder angezeigt werden.</p></div>'
            f'<a class="button ghost" href="../{esc(house_id)}#hc-bilder">Zurück zur Hausakte</a></div>'
            + ("".join(sections) or '<p>Keine geladenen Bilder vorhanden.</p>')
        )
        return modern_layout("Bilder verwalten", page, home_href="../../")

    @app.post("/houses/{house_id}/media-visibility")
    def manage_post(house_id: str, hidden: bool = Form(...),
                    media_ids: list[str] | None = Form(None)) -> RedirectResponse:
        if media_ids:
            set_hidden(house_id, media_ids, hidden)
        return RedirectResponse("media-visibility", status_code=303)

    @app.get("/api/chatgpt/houses/{house_id}/media-visibility")
    def get_visibility(request: Request, house_id: str) -> dict:
        check_api_auth(request)
        return _state(house_id)

    @app.put("/api/chatgpt/houses/{house_id}/media-visibility")
    def put_visibility(request: Request, house_id: str, selection: VisibilitySelection) -> dict:
        check_api_auth(request)
        return set_hidden(house_id, selection.media_ids, selection.hidden)
