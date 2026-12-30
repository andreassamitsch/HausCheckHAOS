from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw
from fastapi import HTTPException
from unittest.mock import patch

from app import maintenance


class MaintenanceTests(unittest.TestCase):
    def test_media_audit_counts_pending_without_calling_them_blocked(self):
        items = [
            {"id": "a", "kind": "image", "download_status": "downloaded",
             "local_path": "/good/a.jpg", "original_url": "https://x/a.jpg"},
            {"id": "b", "kind": "image", "download_status": "pending",
             "original_url": "https://x/a.jpg"},
            {"id": "c", "kind": "image", "download_status": "pending",
             "original_url": None},
            {"id": "d", "kind": "image", "download_status": "failed",
             "download_error": "HTTP 404", "original_url": "https://x/d.jpg"},
        ]
        with patch.object(maintenance, "get_house", return_value={"id": "abc"}), \
             patch.object(maintenance, "list_media", return_value=items), \
             patch.object(maintenance, "list_sources", return_value=[]):
            audit = maintenance.media_audit("abc")
        self.assertEqual(audit["counts"], {"downloaded": 1, "pending": 2, "failed": 1})
        self.assertEqual(audit["pending_duplicate_downloaded_url"], 1)
        self.assertEqual(audit["pending_missing_url"], 1)

    def test_cleanup_resolves_only_redundant_or_url_less_pending(self):
        items = [
            {"id": "a", "kind": "image", "download_status": "downloaded",
             "local_path": "/a.jpg", "original_url": "https://x/a.jpg"},
            {"id": "b", "kind": "image", "download_status": "pending",
             "original_url": "https://x/a.jpg"},
            {"id": "c", "kind": "image", "download_status": "pending",
             "original_url": None},
            {"id": "d", "kind": "image", "download_status": "pending",
             "original_url": "https://x/unseen.jpg"},
        ]
        with patch.object(maintenance, "get_house", return_value={"id": "abc"}), \
             patch.object(maintenance, "list_media", return_value=items), \
             patch.object(maintenance, "update_media") as updated:
            result = maintenance.cleanup_redundant_pending("abc")
        self.assertEqual(result, {"redundant_skipped": 1, "no_url_skipped": 1})
        self.assertEqual([x.args[0] for x in updated.call_args_list], ["b", "c"])

    def test_photo_variants_have_exact_same_family(self):
        full = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036.jpg"
        thumb = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036_thumb.jpg"
        hoved = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036_hoved.jpg"
        other = "https://cache.willhaben.at/mmo/7/906/130/687_-881261036.jpg"
        self.assertEqual(maintenance.image_family_key(full), maintenance.image_family_key(thumb))
        self.assertEqual(maintenance.image_family_key(full), maintenance.image_family_key(hoved))
        self.assertNotEqual(maintenance.image_family_key(full), maintenance.image_family_key(other))
        self.assertEqual(maintenance._variant_priority(full), 0)
        self.assertEqual(maintenance._variant_priority(thumb), 2)

    def test_listing_title_ignores_only_structured_willhaben_suffix(self):
        label = "St. Oswald ob Eibiswald - Ein Landhaus mit Seele - ein Juwel aus 1850"
        relisted = label + ", 190 m², € 339.000,-, (8553 Sankt Oswald ob Eibiswald) - willhaben"
        self.assertEqual(maintenance._normalized_title(label),
                         maintenance._normalized_title(relisted))

    def test_merge_requires_real_evidence_before_creating_backup(self):
        target = {"id": "11111111", "title": "House A", "price_eur": 149000,
                  "living_area_m2": 830, "plot_area_m2": None}
        source = {"id": "22222222", "title": "Different listing", "price_eur": 169000,
                  "living_area_m2": 830, "plot_area_m2": None}
        images = {
            "11111111": [{"kind": "image", "download_status": "downloaded",
                          "content_hash": "shared"}],
            "22222222": [{"kind": "image", "download_status": "downloaded",
                          "content_hash": "shared"}],
        }
        def get_house(house_id):
            return {"11111111": target, "22222222": source}[house_id]
        with patch.object(maintenance, "get_house", side_effect=get_house), \
             patch.object(maintenance, "list_media", side_effect=lambda hid: images[hid]), \
             patch.object(maintenance, "backup_before_merge") as backup:
            with self.assertRaises(Exception):
                maintenance.merge_checked("11111111", "22222222")
            backup.assert_not_called()

    def test_exact_title_and_property_facts_can_be_merged_with_backup(self):
        target = {"id": "11111111", "title": "Same title", "price_eur": 369000,
                  "living_area_m2": 220, "plot_area_m2": 1198}
        source = {**target, "id": "22222222"}
        with patch.object(maintenance, "get_house", side_effect=lambda x: target if x == "11111111" else source), \
             patch.object(maintenance, "list_media", return_value=[]), \
             patch.object(maintenance, "backup_before_merge", return_value="/safe") as backup, \
             patch("app.house_merge.merge_houses", return_value={"target_house_id": "11111111",
                 "source_house_id": "22222222"}) as merged:
            result = maintenance.merge_checked("11111111", "22222222")
        self.assertTrue(result["merged"])
        backup.assert_called_once_with("11111111", "22222222")
        merged.assert_called_once_with("11111111", "22222222")


    def test_reencoded_distinct_photos_with_verified_address_and_same_sale_scope(self):
        target = {"id": "11111111", "title": "Haus mit Gästehaus", "price_eur": 229000,
                  "living_area_m2": 178, "plot_area_m2": 1029, "exact_address": "Test 64, 8553 Test"}
        source = {**target, "id": "22222222", "living_area_m2": 135}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            media = {"11111111": [], "22222222": []}
            for i in range(2):
                # Deliberately different visual motifs, encoded and resized independently.
                im = Image.new("RGB", (1000, 800), (210, 230, 250))
                draw = ImageDraw.Draw(im)
                for n in range(8):
                    for j in range(7):
                        v = (n * 67 + j * 31 + i * (n + j * j) * 55) % 255
                        draw.rectangle((n*125, j*114, n*125+90, j*114+85), fill=(v, 255-v, (v*3)%255))
                for house_id, variant in (("11111111", i), ("22222222", i + 2)):
                    file = path / house_id / f"photo-{variant}.jpg"
                    file.parent.mkdir(exist_ok=True)
                    (im if variant < 2 else im.resize((800, 640))).save(file, quality=92 if variant < 2 else 75)
                    media[house_id].append({"id": str(variant), "kind": "image", "download_status": "downloaded",
                       "content_hash": str(variant), "local_path": str(file), "original_url": f"https://example.test/{file.name}"})
            # Repeated re-encoding of motif zero must not count as a third photo.
            for house_id in media:
                duplicate = dict(media[house_id][0]); duplicate["id"] += "-duplicate"; media[house_id].append(duplicate)
            with patch.object(maintenance, "PROJECTS_DIR", path),                  patch("app.media_visibility.visible_images", side_effect=lambda hid, items: items),                  patch.object(maintenance, "get_house", side_effect=lambda x: target if x == target["id"] else source),                  patch.object(maintenance, "list_media", side_effect=lambda x: media[x]), \
                 patch.object(maintenance, "list_sources", return_value=[{"description": "Das Haupthaus verfügt über eine Wohnnutzfläche von ca. 135 m². Das Gästehaus hat eine Gesamtwohnnutzfläche von rund 43 m²."}]),                  patch.object(maintenance, "backup_before_merge", return_value="/safe") as backup,                  patch("app.house_merge.merge_houses", return_value={"target_house_id": target["id"]}) as merged:
                preview = maintenance.merge_preview(target["id"], source["id"])
                pairs = preview["match"]["similar_photo_pairs"]
                self.assertEqual(preview["match"]["shared_image_hashes"], 0)
                self.assertEqual(len(pairs), 2)
                with self.assertRaises(HTTPException):
                    maintenance.merge_checked(target["id"], source["id"], "same_address_and_photo_verified", pairs)
                with self.assertRaises(HTTPException):
                    maintenance.merge_checked(target["id"], source["id"], "same_address_and_photo_verified", [pairs[0], pairs[0]], "135 m² main house plus 43 m² guesthouse")
                backup.assert_not_called()
                result = maintenance.merge_checked(target["id"], source["id"], "same_address_and_photo_verified", pairs, "135 m² main house plus 43 m² guesthouse")
                self.assertTrue(result["merged"])
                backup.assert_called_once_with(target["id"], source["id"])
                merged.assert_called_once_with(target["id"], source["id"])
                backup.reset_mock()
                source["exact_address"] = "Test 66, 8553 Test"
                with self.assertRaises(HTTPException):
                    maintenance.merge_checked(target["id"], source["id"], "same_address_and_photo_verified", pairs, "135 m² main house plus 43 m² guesthouse")
                backup.assert_not_called()
                source["exact_address"] = target["exact_address"]
                media[source["id"]][1]["original_url"] = "https://example.test/ChatGPT%20Image.jpg"
                reduced = maintenance.merge_preview(target["id"], source["id"])
                self.assertEqual(len(reduced["match"]["similar_photo_pairs"]), 1)
                with self.assertRaises(HTTPException):
                    maintenance.merge_checked(target["id"], source["id"], "same_address_and_photo_verified", pairs, "135 m² main house plus 43 m² guesthouse")
                backup.assert_not_called()

    def test_exact_address_conflict_blocks_even_existing_matching_title_path(self):
        target = {"id": "11111111", "title": "Same title", "price_eur": 369000,
                  "living_area_m2": 220, "plot_area_m2": 1198, "exact_address":"A 1"}
        source = {**target, "id": "22222222", "exact_address":"A 2"}
        with patch.object(maintenance, "get_house", side_effect=lambda x: target if x == target["id"] else source),              patch.object(maintenance, "list_media", return_value=[]),              patch.object(maintenance, "backup_before_merge") as backup:
            with self.assertRaises(HTTPException):
                maintenance.merge_checked(target["id"], source["id"])
            backup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
