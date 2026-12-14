"""Navigation and dashboard/detail workflow regressions using production bootstrap."""
import os
import tempfile
import unittest

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

_TMP = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TMP.name
os.environ["HAUSCHECK_GITHUB_EXCHANGE_ENABLED"] = "false"
os.environ["HAUSCHECK_GMAIL_EXCHANGE_ENABLED"] = "false"

from app.bootstrap import app
from app.house_manage import update_house_details
from app.ingress_link_fix import resolve_ingress_url
from app.storage import create_house


class WorkspaceUiTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_core_navigation_always_available_under_ingress(self):
        for path, label in [("/", "Hausakten"), ("/map", "Karte"), ("/search", "Suche"), ("/settings", "Einstellungen")]:
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            soup = BeautifulSoup(page.text, "html.parser")
            nav = soup.select_one(".bottom-nav.app-nav")
            self.assertEqual([link.get_text(strip=True) for link in nav.select("a")], ["Hausakten", "Karte", "Suche", "Einstellungen"])
            self.assertEqual(nav.select_one('a[aria-current="page"]').get_text(strip=True), label)
        self.assertEqual(resolve_ingress_url("/api/hassio_ingress/test/map", "./"), "/api/hassio_ingress/test/")
        self.assertEqual(resolve_ingress_url("/api/hassio_ingress/test/map", "search"), "/api/hassio_ingress/test/search")

    def test_dashboard_searches_confirmed_addresses_and_persists_filter(self):
        h = create_house({"title": "Helles Wohnhaus", "price_eur": 269000})["id"]
        update_house_details(h, {"exact_address": "Beispielstraße 23, 1234 Testort"})
        page = self.client.get("/", params={"q": "Beispielstraße", "max_price": 300000})
        soup = BeautifulSoup(page.text, "html.parser")
        self.assertEqual(soup.select_one(".hc-dashboard-filter input[name=q]")["value"], "Beispielstraße")
        self.assertIn("269.000 €", soup.select_one(".hc-list-card").get_text(" ", strip=True))
        self.assertEqual(self.client.get("/").status_code, 200)
        page = self.client.get("/", params={"q": "Beispielstraße", "max_price": 200000})
        self.assertNotIn("hc-list-card\">", page.text)
        self.assertIn("Keine passenden Hausakten", page.text)

    def test_detail_structure_preserves_edit_maps_and_management(self):
        h = create_house({"title": "Haus für UI-Test", "price_eur": 269000})["id"]
        update_house_details(h, {"exact_address": "Beispielweg 5, 1234 Testort"})
        soup = BeautifulSoup(self.client.get(f"/houses/{h}").text, "html.parser")
        self.assertEqual(len(soup.select(".hc-jump a")), 4)
        self.assertIsNotNone(soup.select_one(".hc-detail-kicker a[href$='/edit']"))
        self.assertIsNotNone(soup.select_one(".hc-detail-meta .maps-pill"))
        self.assertIsNotNone(soup.select_one("#hc-verwalten form[action$='/refresh']"))
        self.assertIsNotNone(soup.select_one("#hc-verwalten a[href$='/merge']"))
        self.assertIsNotNone(soup.select_one("#hc-quellen form[action$='/expose']"))
        self.assertFalse(soup.select_one("#hc-verwalten").has_attr("open"))


if __name__ == "__main__":
    unittest.main()
