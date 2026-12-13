"""Location regressions on the complete production bootstrap and a temporary DB."""
import os
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from fastapi.testclient import TestClient

_TEMP_DATA = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TEMP_DATA.name
os.environ["HAUSCHECK_API_TOKEN"] = "test-location-token"

from app.bootstrap import app
from app.house_manage import update_house_details
from app.storage import create_house, get_house


class HouseLocationTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.hid = create_house({
            "title": "Test-Hausakte", "location_text": "1234 Testort",
            "price_eur": 299000, "address_status": "municipality_only",
        })["id"]
        self.detail = f"/houses/{self.hid}"
        self.api = f"/api/chatgpt/houses/{self.hid}"
        self.auth = {"Authorization": "Bearer test-location-token"}

    def test_mobile_detail_renders_existing_verified_address_and_blank_research(self):
        text = self.client.get(self.detail).text
        self.assertIn("Noch nicht ermittelt", text)
        self.assertLess(text.index("Standort des Hauses"), text.index("<h2>Bewertung</h2>"))
        update_house_details(self.hid, {"exact_address": "Beispielstraße 3"})
        text = self.client.get(self.detail).text
        self.assertIn("Genaue Adresse", text)
        self.assertIn("Beispielstraße 3", text)
        self.assertIn("1234 Testort", text)

    def test_scope_and_validation(self):
        location_url = f"{self.api}/location"
        payload = {"exact_address": "Beispielstraße 3", "basis": "Öffentliches Objekt-Exposé"}
        self.assertEqual(self.client.put(location_url, json=payload).status_code, 401)
        self.assertEqual(self.client.put(location_url, headers=self.auth, json={
            **payload, "basis": "",
        }).status_code, 422)
        self.assertEqual(self.client.put(location_url, headers=self.auth, json={
            **payload, "approximate_area": "Testgebiet",
        }).status_code, 422)
        result = self.client.put(location_url, headers=self.auth, json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.client.get(self.api, headers=self.auth).json()["house"]["researched_location"],
                         result.json()["researched_location"])
        house = get_house(self.hid)
        self.assertEqual(house["location_text"], "1234 Testort")
        self.assertEqual(house["address_status"], "municipality_only")
        self.assertEqual(house["price_eur"], 299000)

    def test_edit_page_submit_shows_approximate_and_escapes_text(self):
        edit = self.client.get(f"{self.detail}/edit")
        self.assertIn('name="approximate_area"', edit.text)
        result = self.client.post(f"{self.detail}/location", data={
            "approximate_area": "Westlicher Ortsrand",
            "basis": "Luftbild <script>Testmarker</script>",
        }, follow_redirects=False)
        self.assertEqual(result.status_code, 303, result.text)
        self.assertEqual(result.headers["location"], f"../{self.hid}#hausstandort")
        text = self.client.get(self.detail).text
        self.assertIn("Eingegrenzte Lage (nicht bestätigt)", text)
        self.assertIn("Westlicher Ortsrand", text)
        self.assertIn("&lt;script&gt;Testmarker&lt;/script&gt;", text)

    def test_existing_location_evidence_links_are_clickable_and_escaped(self):
        update_house_details(self.hid, {
            "exact_address": "Beispielstraße 3",
            "location_basis": (
                "Street View (https://www.google.com/maps/@?api=1&map_action=pano&pano=test). "
                "Unsicher: javascript:alert(1) <img src=x onerror=alert(1)>"
            ),
        })
        text = self.client.get(self.detail).text
        url = "https://www.google.com/maps/@?api=1&amp;map_action=pano&amp;pano=test"
        self.assertIn(f'href="{url}" target="_blank" rel="noopener noreferrer"', text)
        self.assertIn(f'{url}</a>).', text)
        self.assertNotIn('href="javascript:', text)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", text)

    def test_maps_pill_on_hero_detail_and_dashboard_distinguishes_precision(self):
        def query(a):
            self.assertEqual(urlsplit(a["href"]).netloc, "www.google.com")
            self.assertEqual(a["rel"], ["noopener", "noreferrer"])
            return parse_qs(urlsplit(a["href"]).query)["query"][0]

        soup = BeautifulSoup(self.client.get(self.detail).text, "html.parser")
        pill = soup.select_one(".object-hero-meta a.maps-pill")
        self.assertIn("Inseratsort in Google Maps", pill.get_text())
        self.assertEqual(pill["data-location-precision"], "listing")
        self.assertEqual(query(pill), "1234 Testort, Österreich")
        self.assertIn(".object-hero-meta a.maps-pill { pointer-events:auto; }", self.client.get(self.detail).text)

        update_house_details(self.hid, {"researched_area": "Westlicher Ortsrand (Hinweis noch nicht bestätigt)"})
        soup = BeautifulSoup(self.client.get(self.detail).text, "html.parser")
        pill = soup.select_one(".object-hero-meta a.maps-pill")
        self.assertIn("Ungefähre Lage", pill.get_text())
        self.assertEqual(pill["data-location-precision"], "approximate")
        self.assertEqual(query(pill), "Westlicher Ortsrand, Österreich")

        update_house_details(self.hid, {"exact_address": "Beispielstraße 3 & Hof, 1234 Testort"})
        soup = BeautifulSoup(self.client.get(self.detail).text, "html.parser")
        hero_map = soup.select_one(".object-hero-meta a.maps-pill")
        self.assertEqual(hero_map["data-location-precision"], "exact")
        exact_query = "Beispielstraße 3 & Hof, 1234 Testort, Österreich"
        self.assertEqual(query(hero_map), exact_query)
        self.assertEqual(query(soup.select_one("#hausstandort a.maps-pill")), exact_query)
        grid = BeautifulSoup(self.client.get("/").text, "html.parser")
        card = grid.select_one(f'.house-card:has(a.house-card-title[href="houses/{self.hid}"])')
        self.assertEqual(query(card.select_one("a.maps-pill")), exact_query)

    def test_no_maps_pill_when_no_location_is_known(self):
        update_house_details(self.hid, {"location_text": ""})
        soup = BeautifulSoup(self.client.get(self.detail).text, "html.parser")
        self.assertIsNone(soup.select_one("a.maps-pill"))

    def test_ingress_relative_form_and_redirect(self):
        ingress = {"X-Ingress-Path": "/api/hassio_ingress/test"}
        edit = self.client.get(f"{self.detail}/edit", headers=ingress)
        self.assertIn('action="location"', edit.text)
        result = self.client.post(f"{self.detail}/location", data={
            "exact_address": "Beispielweg 5", "basis": "Test-Exposé",
        }, follow_redirects=False, headers=ingress)
        self.assertEqual(result.status_code, 303, result.text)
        self.assertIn("Beispielweg 5", self.client.get(self.detail, headers=ingress).text)


if __name__ == "__main__":
    unittest.main()
