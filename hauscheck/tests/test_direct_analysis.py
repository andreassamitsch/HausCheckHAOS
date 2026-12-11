import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image
from app import direct_analysis as direct


class DirectAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "exports").mkdir()
        self.path = root / "exports" / "hauscheck_export_h_test.zip"
        self.request = {"house_id": "h", "analysis_request_id": "r"}
        jpg = io.BytesIO()
        Image.new("RGB", (800, 600), "blue").save(jpg, "JPEG")
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("analysis_request.json", json.dumps(self.request))
            archive.writestr("evidence.json", "ä" * 10000)
            archive.writestr("documents/test.pdf", b"x" * 25001)
            archive.writestr("images/01.jpg", jpg.getvalue())
        for name, value in [("project_dir", lambda _: root),
                            ("get_house", lambda _: {"id": "h", "status": "active"}),
                            ("load_latest_request", lambda _: self.request)]:
            p = patch.object(direct, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.snapshot = direct.get_manifest("h", "r")["snapshot"]

    def test_chunks(self):
        p = direct.get_file("h", "r", self.snapshot, 2)
        self.assertEqual(p["next_offset"], 12000)
        q = direct.get_file("h", "r", self.snapshot, 2, 12000)
        r = direct.get_file("h", "r", self.snapshot, 2, 24000)
        self.assertIsNone(r["next_offset"])
        self.assertEqual(b"".join(base64.b64decode(x["data"]) for x in [p,q,r]), b"x"*25001)
        t = direct.get_file("h", "r", self.snapshot, 1, encoding="text")
        self.assertEqual(t["text"], "ä"*4000)
        self.assertEqual(t["next_offset"], 4000)

    def test_preview(self):
        preview = direct.get_preview("h", "r", self.snapshot, 3)
        data = base64.b64decode(preview["data"])
        self.assertLessEqual(len(data), 24000)
        with Image.open(io.BytesIO(data)) as img:
            self.assertEqual(img.format, "JPEG")

    def test_stale(self):
        with self.assertRaises(HTTPException) as e:
            direct.get_file("h", "r", "wrong", 1)
        self.assertEqual(e.exception.status_code, 409)
        self.request["analysis_request_id"] = "new"
        with self.assertRaises(HTTPException) as e:
            direct.get_manifest("h", "r")
        self.assertEqual(e.exception.status_code, 409)

    def test_force_prepare(self):
        def new_package(house_id):
            self.request = {"house_id": house_id, "analysis_request_id": "new"}
        with patch("app.analysis_request_guard.create_analysis_zip_with_request", side_effect=new_package) as exporter, patch.object(direct.package, "load_analysis", return_value={"analysis_request_id": "r"}), patch.object(direct, "set_pipeline_stage") as stage:
            self.assertEqual(direct.prepare_local("h", force=True)["analysis_request_id"], "new")
            exporter.assert_called_once_with("h")
            self.assertEqual(stage.call_args.args[1], "waiting_analysis")
        with patch("app.analysis_request_guard.create_analysis_zip_with_request"):
            with self.assertRaises(HTTPException) as e:
                direct.prepare_local("h", force=True)
            self.assertEqual(e.exception.status_code, 409)

    def test_active_result_is_still_readable_when_refresh_is_deferred(self):
        self.request["refresh_after_current"] = True
        self.assertEqual(direct.get_manifest("h", "r")["snapshot"], self.snapshot)

    def test_automatic_refresh_defers_without_replacing_active_request(self):
        def new_package(house_id):
            self.request = {"house_id": house_id, "analysis_request_id": "new",
                            "content_fingerprint": "changed"}
        def save_pending(house_id, value):
            self.request = value
        with patch.object(direct.package, "create_analysis_zip", side_effect=new_package), \
             patch.object(direct.package, "load_analysis", return_value=None), \
             patch.object(direct, "save_latest_request", side_effect=save_pending), \
             patch.object(direct, "set_pipeline_stage") as stage:
            result = direct.prepare_local("h")
        self.assertEqual(result["analysis_request_id"], "r")
        self.assertTrue(result["refresh_after_current"])
        self.assertEqual(result["deferred_content_fingerprint"], "changed")
        self.assertEqual(stage.call_args.args[1], "waiting_analysis")

    def test_deferred_refresh_is_prepared_after_successful_import(self):
        self.request["refresh_after_current"] = True
        data = dict(house_id="h", analysis_request_id="r", new_score=75, confidence="mittel",
                    analysis_date="2026-12-10T10:00:00+00:00", summary="Test", recommendation="Prüfen")
        with patch.object(direct.package, "load_analysis", return_value=None), \
             patch.object(direct.package, "save_analysis"), \
             patch.object(direct, "prepare_local", return_value={"analysis_request_id": "new"}) as prepared:
            result = direct.submit("h", "r", self.snapshot, data)
        self.assertTrue(result["saved"])
        self.assertTrue(result["deferred_requeued"])
        prepared.assert_called_once_with("h")

    def test_submit(self):
        data = dict(house_id="h", analysis_request_id="r", new_score=75, confidence="mittel",
                    analysis_date="2026-12-10T10:00:00+00:00", summary="Test", recommendation="Prüfen")
        with patch.object(direct.package, "load_analysis", return_value=None), patch.object(direct.package, "save_analysis") as save:
            self.assertTrue(direct.submit("h", "r", self.snapshot, data)["saved"])
            self.assertEqual(save.call_args.args[1]["source"], "ha_mcp_direct")
            with self.assertRaises(HTTPException):
                direct.submit("h", "r", self.snapshot, dict(data, new_score=101))
        with patch.object(direct.package, "load_analysis", return_value=data), patch.object(direct.package, "save_analysis") as save:
            self.assertTrue(direct.submit("h", "r", self.snapshot, data)["already_completed"])
            save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
