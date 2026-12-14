"""Offline portal signals, multiple sources and reversible preservation."""
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient

_TMP = tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"] = _TMP.name
os.environ["HAUSCHECK_GITHUB_EXCHANGE_ENABLED"] = "false"
os.environ["HAUSCHECK_GMAIL_EXCHANGE_ENABLED"] = "false"

from app.bootstrap import app
from app.listing_availability import CHECK_INTERVAL, check_listings_once, offline_signal, record_observation
from app.storage import add_media, create_house, create_source, get_house, get_media

URL = "https://www.willhaben.at/iad/immobilien/d/haus/objekt-1234567"
ALT = "https://www.willhaben.at/iad/immobilien/d/haus/anderes-inserat-7654321"
EXPIRED = "/iad/immobilien/haus-kaufen/steiermark/?fromExpiredAdId=1234567"


class AvailabilityTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.house = create_house({"title": "Archiv Testhaus"})["id"]
        self.source = create_source(self.house, {"source_name": "willhaben", "source_url": URL})["id"]
        self.media = add_media(self.house, {"kind": "image", "download_status": "downloaded"})["id"]
        self.client = TestClient(app)

    def test_only_explicit_same_listing_redirect_counts(self):
        self.assertIn("1234567", offline_signal(URL, 308, EXPIRED))
        self.assertIsNone(offline_signal(URL, 308, EXPIRED.replace("1234567", "7654321")))
        self.assertIsNone(offline_signal(URL, 302, "/iad/immobilien/haus-kaufen"))
        self.assertIsNone(offline_signal(URL, 302, "https://other.invalid" + EXPIRED))
        for status in (200, 403, 404, 429, 503):
            self.assertIsNone(offline_signal(URL, status, EXPIRED))

    async def test_archive_only_after_a_second_confirmed_check_of_all_sources(self):
        alternate = create_source(self.house, {"source_name": "willhaben", "source_url": ALT})["id"]
        class Fake:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return None

            @asynccontextmanager
            async def stream(self, _method, url):
                from types import SimpleNamespace
                yield SimpleNamespace(status_code=308 if url == URL else 200,
                                      headers={"Location": EXPIRED} if url == URL else {})

        with patch("app.listing_availability.httpx.AsyncClient", return_value=Fake()), patch("app.listing_availability.asyncio.sleep"):
            self.assertEqual(await check_listings_once(), 0)
            self.assertEqual(get_house(self.house)["status"], "new")
            with patch("app.listing_availability.time.time", return_value=1900000000):
                self.assertEqual(await check_listings_once(), 0)
            self.assertEqual(get_house(self.house)["status"], "new")

        record_observation(alternate, ALT, "expired", 1900000000 + CHECK_INTERVAL)
        record_observation(alternate, ALT, "expired", 1900000000 + 2 * CHECK_INTERVAL)
        record_observation(self.source, URL, "expired", 1900000000 + 2 * CHECK_INTERVAL)
        with patch("app.listing_availability.httpx.AsyncClient", return_value=Fake()), patch("app.listing_availability.time.time", return_value=1900000000 + 2 * CHECK_INTERVAL):
            self.assertEqual(await check_listings_once(), 1)
        self.assertEqual(get_house(self.house)["status"], "rejected")
        self.assertIsNotNone(get_media(self.media))
        self.assertNotIn("Archiv Testhaus", self.client.get("/").text)
        archive = self.client.get("/rejected")
        self.assertIn("Offline-Inserate", archive.text)
        self.assertIn("Archiv Testhaus", archive.text)
        restore = self.client.post(f"/houses/{self.house}/restore", follow_redirects=False)
        self.assertEqual(restore.status_code, 303)
        self.assertEqual(get_house(self.house)["status"], "new")


if __name__ == "__main__":
    unittest.main()
