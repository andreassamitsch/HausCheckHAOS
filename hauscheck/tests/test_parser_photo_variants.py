from __future__ import annotations

import unittest

from app.parser import collapse_willhaben_photo_variants, parse_willhaben_listing


class WillhabenPhotoVariantTests(unittest.TestCase):
    def test_prefers_full_resolution_even_when_thumb_arrives_first(self):
        base = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036"
        second = "https://cache.willhaben.at/mmo/5/140/094/2725_-880071857"
        urls = [
            base + "_thumb.jpg",
            second + "_hoved.jpg",
            base + "_hoved.jpg",
            base + ".jpg",
            second + ".jpg",
            second + "_thumb.jpg",
        ]
        self.assertEqual(
            collapse_willhaben_photo_variants(urls),
            [base + ".jpg", second + ".jpg"],
        )

    def test_does_not_collapse_different_listings_or_photo_ids(self):
        a = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036.jpg"
        b = "https://cache.willhaben.at/mmo/7/906/130/687_-881261036.jpg"
        c = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261037.jpg"
        self.assertEqual(collapse_willhaben_photo_variants([a,b,c]), [a,b,c])

    def test_keeps_only_available_quality_when_full_absent(self):
        base = "https://cache.willhaben.at/mmo/5/140/094/2725_-881261036"
        self.assertEqual(
            collapse_willhaben_photo_variants([base + "_thumb.jpg",base + "_hoved.jpg"]),
            [base + "_hoved.jpg"],
        )

    def test_unrelated_images_kept_unchanged(self):
        a = "https://cdn.example.org/product/house-thumb.jpg"
        b = "https://cdn.example.org/product/house.jpg"
        self.assertEqual(collapse_willhaben_photo_variants([a,b]), [a,b])


if __name__ == "__main__":
    unittest.main()
