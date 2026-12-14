"""Tests for the production dashboard's private house map."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

_TMP = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TMP.name
os.environ["HAUSCHECK_GITHUB_EXCHANGE_ENABLED"] = "false"
os.environ["HAUSCHECK_GMAIL_EXCHANGE_ENABLED"] = "false"

from app.bootstrap import app
from app.house_manage import update_house_details
from app.house_map import address_parts, exact_point
from app.storage import connect, create_house


def feature(postcode="1234", street="Testweg", number="2", lng=15.1, lat=46.7):
    return {"properties": {"plz": postcode, "strasse": street, "hnr": number, "objectType": "11"},
            "geometry": {"type": "Point", "coordinates": [lng, lat]}}


class HouseMapTest(unittest.TestCase):
    def setUp(self):
        with connect() as db:
            db.execute("DELETE FROM houses")
            db.execute("DELETE FROM house_map_geocode")
        self.client = TestClient(app)

    def house(self, title="Testhaus", address=None, rejected=False):
        house = create_house({"title": title, "location_text": "1234 Testort", "price_eur": 299000,
                              "living_area_m2": 142})["id"]
        update_house_details(house, {"exact_address": address, "researched_area": "Ortsrand"})
        if rejected:
            with connect() as db:
                db.execute("UPDATE houses SET status = 'rejected' WHERE id = ?", (house,))
        return house

    def test_dashboard_and_map_use_ingress_relative_urls(self):
        headers = {"X-Ingress-Path": "/api/hassio_ingress/test"}
        self.assertIn('href="map"', self.client.get("/", headers=headers).text)
        response = self.client.get("/map", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn('href="./"', response.text)
        self.assertIn('src="map-assets/vendor/leaflet.js"', response.text)
        self.assertEqual(self.client.get("/map-assets/vendor/leaflet.js").status_code, 200)

    def test_exact_only_rejected_excluded_and_markup_escaped(self):
        good = self.house("</script><img src=x onerror=alert(1)>", "Testweg 2, 1234 Testort")
        unknown = self.house()
        rejected = self.house("Archiv", "Testweg 3, 1234 Testort", True)
        response = self.client.get("/map")
        soup = BeautifulSoup(response.text, "html.parser")
        rows = {r["id"]: r for r in json.loads(soup.select_one("#hc-map-data").string)}
        self.assertEqual(set(rows), {good, unknown})
        self.assertEqual(rows[good]["price"], 299000)
        self.assertEqual(rows[good]["area"], 142)
        self.assertNotIn("</script><img src=x", response.text)
        with patch("app.house_map.resolve_points", return_value=[[46.7, 15.1]]) as fn:
            self.assertEqual(self.client.get(f"/map/point/{unknown}").json(), {"points": []})
            self.assertEqual(self.client.get(f"/map/point/{rejected}").status_code, 404)
            fn.assert_not_called()
            for _ in range(2):
                response = self.client.get(f"/map/point/{good}")
                self.assertEqual(response.json(), {"points": [[46.7, 15.1]]})
            fn.assert_called_once_with(("1234", "Testweg", ["2"]))
            update_house_details(good, {"exact_address": "Testweg 25, 1234 Testort"})
            self.client.get(f"/map/point/{good}")
            self.assertEqual(fn.call_count, 2)

    def test_saved_point_is_used_only_for_matching_confirmed_address(self):
        house = self.house(address="Testweg 2, 1234 Testort")
        analysis = {"location_assessment": {"location_status": "exact",
                    "exact_address": "Testweg 2, 1234 Testort", "coordinates": {"lat": 46.7, "lon": 15.1}}}
        with patch("app.analysis_package.load_analysis", return_value=analysis), patch("app.house_map.resolve_points", return_value=[]) as fn:
            self.assertEqual(self.client.get(f"/map/point/{house}").json(), {"points": [[46.7, 15.1]]})
            fn.assert_not_called()
            update_house_details(house, {"exact_address": "Testweg 25, 1234 Testort"})
            self.assertEqual(self.client.get(f"/map/point/{house}").json(), {"points": []})
            fn.assert_called_once()

    def test_exact_matching_never_uses_wrong_postcode_nearby_number_or_ambiguous_point(self):
        self.assertEqual(address_parts("Testweg 2 und 2a, 1234 Testort", ""), ("1234", "Testweg", ["2", "2a"]))
        self.assertIsNone(address_parts("Testort, 1234 Testort", ""))
        self.assertEqual(exact_point([feature(postcode="9999"), feature(number="22"), feature()], "1234", "Testweg", "2"), [46.7, 15.1])
        self.assertIsNone(exact_point([feature(), feature(lng=15.2)], "1234", "Testweg", "2"))
        self.assertIsNone(exact_point([feature(number="22")], "1234", "Testweg", "2"))


if __name__ == "__main__":
    unittest.main()
