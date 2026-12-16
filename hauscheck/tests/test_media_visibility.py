"""Reversible sample-image suppression through the real UI and analysis routes."""
import io
import os
import tempfile
import unittest
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

_TMP = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TMP.name
os.environ["HAUSCHECK_API_TOKEN"] = "visibility-test-token"

from app.bootstrap import app
from app import analysis_package
from app.house_manage import update_house_details
from app.house_merge import preview_for_dashboard, set_preview_media
from app.storage import add_media, create_house, get_house, project_dir

AUTH = {"Authorization": "Bearer visibility-test-token"}
URL = "https://pictures.immobilienscout24.de/prod.example/pictureserver/loadPicture?q=85&id=stock-example"


class VisibilityTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.hid = create_house({"title": "Test-Haus"})["id"]
        self.detail = f"/houses/{self.hid}"
        self.ui = self.detail + "/media-visibility"
        self.api = f"/api/chatgpt/houses/{self.hid}/media-visibility"
        self.cover_api = f"/api/chatgpt/houses/{self.hid}/cover"
        self.stock = self.image(self.hid, "muster", URL)
        self.real = self.image(self.hid, "echt", "", "green")

    def image(self, house, name, url, color="red"):
        f = project_dir(house) / "images" / f"{name}.jpg"
        f.parent.mkdir(exist_ok=True, parents=True)
        Image.new("RGB", (380, 240), color).save(f)
        return add_media(house, {"kind": "image", "original_url": url, "local_path": str(f),
                                 "download_status": "downloaded", "width": 380, "height": 240})["id"]

    def test_ui_hide_restore_cover_and_export(self):
        set_preview_media(self.hid, self.stock)
        self.assertIn("Bilder verwalten", self.client.get(self.detail).text)
        self.assertIn("Ausgewählte ausblenden", self.client.get(self.ui).text)
        response = self.client.post(self.ui, data={"media_ids": self.stock, "hidden": "true"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "media-visibility")
        self.assertNotIn(f"../media/{self.stock}", self.client.get(self.detail).text)
        self.assertIn(f"../media/{self.real}", self.client.get(self.detail).text)
        self.assertIn("Ausgeblendete Bilder (1)", self.client.get(self.ui).text)
        self.assertIn(f"media/{self.real}", preview_for_dashboard(get_house(self.hid)))
        self.assertEqual(self.client.get(f"/media/{self.stock}").status_code, 200)
        self.assertIsNone(get_house(self.hid).get("preview_media_id"))
        self.assertEqual(self.client.put(self.cover_api, headers=AUTH, json={"media_id": self.stock}).status_code, 409)
        with zipfile.ZipFile(analysis_package.create_analysis_zip(self.hid)) as export:
            images = [p for p in export.namelist() if p.startswith("images/") and p.endswith(".jpg")]
            self.assertEqual(len(images), 1)
            with Image.open(io.BytesIO(export.read(images[0]))) as im:
                self.assertGreater(im.getpixel((0, 0))[1], im.getpixel((0, 0))[0])
        restored = self.client.post(self.ui, data={"media_ids": self.stock, "hidden": "false"})
        self.assertEqual(restored.status_code, 200)
        self.assertIn(f"../media/{self.stock}", self.client.get(self.detail).text)

    def test_api_cross_house_guard_refresh_variant_and_fallback(self):
        other_house = create_house({"title": "Anderes Haus"})["id"]
        other = self.image(other_house, "identisches-muster", URL)
        hide = {"media_ids": [self.stock], "hidden": True}
        self.assertEqual(self.client.put(self.api, json=hide).status_code, 401)
        self.assertEqual(self.client.put(self.api, headers=AUTH,
                                         json={"media_ids": [self.stock, other], "hidden": True}).status_code, 422)
        self.assertTrue(all(not m["hidden"] for m in self.client.get(self.api, headers=AUTH).json()["images"]))
        update_house_details(self.hid, {"preview_image_url": URL})
        response = self.client.put(self.api, headers=AUTH,
                                   json={"media_ids": [self.stock, self.real], "hidden": True})
        self.assertEqual(response.status_code, 200)
        variant = self.image(self.hid, "neu-importiert", URL.replace("q=85", "q=70"))
        cover = self.client.get(self.cover_api, headers=AUTH).json()
        self.assertEqual(cover["images"], [])
        self.assertNotIn(URL, self.client.get(self.detail).text)
        self.assertNotIn(URL, preview_for_dashboard(get_house(self.hid)))
        self.assertIn(f"media/{other}", preview_for_dashboard(get_house(other_house)))
        response = self.client.put(self.api, headers=AUTH, json={"media_ids": [variant], "hidden": False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual({m["media_id"] for m in response.json()["images"] if not m["hidden"]}, {self.stock, variant})


if __name__ == "__main__":
    unittest.main()
