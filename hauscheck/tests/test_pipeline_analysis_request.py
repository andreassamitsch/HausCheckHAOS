from __future__ import annotations

import unittest
from unittest.mock import patch

from app import direct_analysis, pipeline_status


class PipelineRequestIdentityTests(unittest.TestCase):
    def test_matching_imported_request_is_current_despite_stale_timestamps(self):
        status = {"stage": "waiting_analysis", "exported_at": "2026-12-10T12:00:00+00:00",
                  "analysis_imported_at": "2026-07-29T05:30:00+00:00"}
        metadata = {"exists": True, "analysis_date": "2026-07-29T05:28:00+00:00",
                    "file_updated_at": "2026-07-29T05:30:00+00:00", "analysis_request_id": "id-1"}
        self.assertTrue(pipeline_status._analysis_is_current(
            status, metadata, {"analysis_request_id": "id-1"}))

    def test_nonmatching_and_deferred_requests_still_wait(self):
        status = {"stage": "waiting_analysis", "exported_at": "2026-12-10T12:00:00+00:00"}
        metadata = {"exists": True, "analysis_request_id": "id-1",
                    "analysis_date": "2026-07-29T05:28:00+00:00"}
        self.assertFalse(pipeline_status._analysis_is_current(
            status, metadata, {"analysis_request_id": "id-2"}))
        self.assertFalse(pipeline_status._analysis_is_current(
            status, metadata, {"analysis_request_id": "id-1", "refresh_after_current": True}))

    def test_sold_title_excluded_without_mutating_house(self):
        houses = [{"id": "sold", "title": "Erfolgreich Verkauft!", "status": "new"},
                  {"id": "open", "title": "Haus mit Garten", "status": "new"}]
        with patch.object(direct_analysis, "list_houses", return_value=houses), \
             patch.object(direct_analysis, "get_pipeline_status", return_value={"analysis_current": False, "stage": "waiting_analysis", "pending_count": 0}), \
             patch.object(direct_analysis, "load_latest_request", return_value={"analysis_request_id": "id"}):
            result = direct_analysis.pending()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["house_id"], "open")
        self.assertEqual(houses[0]["status"], "new")


if __name__ == "__main__":
    unittest.main()
