from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import analysis_request_guard as guard


class AnalysisRequestGuardTests(unittest.TestCase):
    def test_inflight_package_remains_byte_identical_during_refresh(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            exports = root / "exports"
            exports.mkdir()
            target = exports / "hauscheck_export_h_test.zip"
            state = {"request": None, "price": 300000}

            def exporter(_house_id):
                with zipfile.ZipFile(target, "w") as archive:
                    archive.writestr("README_PROMPT.md", "Analyse")
                    archive.writestr("listing.json", json.dumps({
                        "house": {"id": "h", "title": "test", "price_eur": state["price"]},
                        "sources": [], "media_count": 0,
                    }))
                    archive.writestr("evidence.json", '{"evidence":[]}')
                    archive.writestr("import_schema.json", '{"type":"object"}')
                return target

            def save(_house_id, request):
                state["request"] = dict(request)

            with patch.object(guard, "_ORIGINAL_CREATE_ZIP", exporter), \
                 patch.object(guard, "project_dir", return_value=root), \
                 patch.object(guard, "load_latest_request", side_effect=lambda _: state["request"]), \
                 patch.object(guard, "save_latest_request", side_effect=save), \
                 patch("app.storage.get_house", return_value={"id": "h", "title": "test"}), \
                 patch("app.analysis_package.load_analysis", return_value=None):
                guard.create_analysis_zip_with_request("h")
                original = target.read_bytes()
                first_id = state["request"]["analysis_request_id"]

                guard.create_analysis_zip_with_request("h")
                self.assertEqual(state["request"]["analysis_request_id"], first_id)
                self.assertEqual(target.read_bytes(), original)

                state["price"] = 310000
                guard.create_analysis_zip_with_request("h")
                self.assertNotEqual(state["request"]["analysis_request_id"], first_id)
                old_archive = exports / f"hauscheck_export_h_request_{first_id}.zip"
                self.assertTrue(old_archive.exists())
                self.assertEqual(old_archive.read_bytes(), original)
                with zipfile.ZipFile(target) as archive:
                    newest = json.loads(archive.read("analysis_request.json"))
                self.assertEqual(newest["analysis_request_id"], state["request"]["analysis_request_id"])


if __name__ == "__main__":
    unittest.main()
