"""Portal cover ordering, existing snapshot fallback and protected visual selection."""
import json
import os
import tempfile
import unittest

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from PIL import Image

_TMP = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TMP.name
os.environ["HAUSCHECK_API_TOKEN"] = "cover-test-token"

from app.bootstrap import app
from app.house_manage import update_house_details
from app.house_merge import preview_for_dashboard, set_preview_media
from app.parser import cover_photo_key, parse_willhaben
from app.storage import add_media, create_house, create_source, get_house, project_dir

SRC = "https://www.willhaben.at/iad/immobilien/d/haus/objekt-1234567"
FIRST = "https://cache.willhaben.at/mmo/7/123/456/4567_-999.jpg"
SECOND = "https://cache.willhaben.at/mmo/7/123/456/4567_-111.jpg"
HTML = f'''<html><meta property="og:image" content="{FIRST.replace(".jpg", "_hoved.jpg")}">
<body><img src="{SECOND}" alt="Bild 2 von 2"><img src="{FIRST}" alt="Bild 1 von 2"></body></html>'''
AUTH = {"Authorization": "Bearer cover-test-token"}


class CoverTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.hid = create_house({"title": "Test-Haus"})["id"]
        root = project_dir(self.hid)
        listing = root / "html" / "listing.html"
        listing.write_text(HTML)
        source = create_source(self.hid, {"source_name": "willhaben", "source_url": SRC, "raw_html_path": str(listing)})
        self.bad = self.add_image(SECOND, root, source["id"], "bathroom")
        self.good = self.add_image(FIRST, root, source["id"], "outside")
        self.url = f"/api/chatgpt/houses/{self.hid}/cover"

    def add_image(self, url, root, source_id, name):
        image = root / "images" / f"{name}.jpg"
        image.parent.mkdir(exist_ok=True, parents=True)
        Image.new("RGB", (380, 240), "#366244").save(image)
        return add_media(self.hid, {"source_id": source_id, "kind": "image", "original_url": url,
                                   "local_path": str(image), "download_status": "downloaded",
                                   "width": 380, "height": 240})["id"]

    def test_parser_prefers_portal_cover_even_when_inner_image_is_first_in_html(self):
        self.assertEqual(parse_willhaben(SRC, HTML).image_urls[:2], [FIRST, SECOND])
        self.assertEqual(cover_photo_key(FIRST), cover_photo_key(FIRST.replace(".jpg", "_thumb.jpg")))
        self.assertNotEqual(cover_photo_key("https://cdn.example.com/image?id=1"), cover_photo_key("https://cdn.example.com/image?id=2"))

    def test_existing_listing_uses_same_actual_title_in_both_views(self):
        self.assertIn(f'src="media/{self.good}"', preview_for_dashboard(get_house(self.hid)))
        detail = self.client.get(f"/houses/{self.hid}").text
        self.assertIn(f'aria-label="Galerie öffnen"><img src="../media/{self.good}"', detail)
        set_preview_media(self.hid, self.bad)
        self.assertIn(f'src="media/{self.bad}"', preview_for_dashboard(get_house(self.hid)))

    def test_map_reuses_title_image_and_preserves_a_manual_override(self):
        update_house_details(self.hid, {"exact_address": "Testweg 2, 1234 Testort"})

        def map_cover(hid):
            response = self.client.get("/map", headers={"X-Ingress-Path": "/api/hassio_ingress/test"})
            data = BeautifulSoup(response.text, "html.parser").select_one("#hc-map-data").string
            return next(house["cover_media_id"] for house in json.loads(data) if house["id"] == hid)

        self.assertEqual(map_cover(self.hid), self.good)
        set_preview_media(self.hid, self.bad)
        self.assertEqual(map_cover(self.hid), self.bad)
        self.assertEqual(self.client.get(f"/media/{self.bad}").status_code, 200)

        no_cover = create_house({"title": "Haus ohne lokale Bilder"})["id"]
        update_house_details(no_cover, {"exact_address": "Testweg 4, 1234 Testort"})
        self.assertIsNone(map_cover(no_cover))

    def test_automation_cannot_replace_a_saved_choice_or_choose_other_houses_image(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.get(self.url, headers=AUTH).json()["active_media_id"], self.good)
        self.assertEqual(self.client.get(f"{self.url}/preview/{self.good}", headers=AUTH).status_code, 200)
        self.assertEqual(self.client.put(self.url, headers=AUTH, json={"media_id": "wrong"}).status_code, 404)
        self.assertEqual(self.client.put(self.url, headers=AUTH, json={"media_id": self.good}).status_code, 200)
        self.assertEqual(self.client.put(self.url, headers=AUTH, json={"media_id": self.bad}).status_code, 409)
        self.assertEqual(self.client.get(self.url, headers=AUTH).json()["saved_media_id"], self.good)


if __name__ == "__main__":
    unittest.main()
