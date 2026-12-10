import unittest
from unittest.mock import patch
import io, base64
from PIL import Image
from fastapi import HTTPException
import app

class TestGeo(unittest.TestCase):
    def test_links(self):
        r=app.links(46.695,15.28)
        self.assertIn("map_action=pano",r["google_streetview"])
        self.assertIn("basemap=satellite",r["google_maps"])
    def test_bounds(self):
        for p in [(0,0),(float("nan"),15)]:
            with self.assertRaises(HTTPException): app.links(*p)
    def test_allowed_hosts(self):
        self.assertTrue(app.approved_photo("https://storage13.openstreetcam.org/files/photo/test.jpg"))
        for u in ["http://storage13.openstreetcam.org/files/photo/a","https://127.0.0.1/files/photo/a","https://storage13.openstreetcam.org.evil.com/files/photo/a","https://storage13.openstreetcam.org:8080/files/photo/a"]:
            self.assertFalse(app.approved_photo(u))
    def test_aerial_and_chunks(self):
        b=io.BytesIO()
        Image.new("RGB",(256,256),"green").save(b,"JPEG")
        with patch.object(app,"bounded_get",return_value=b.getvalue()) as mock:
            info=app.aerial(46.695,15.28,18,"orthofoto")
        self.assertEqual(mock.call_count,9)
        self.assertEqual(info["width"],512)
        parts=[]; off=0
        while off is not None:
            v=app.image_chunk(info["image_id"],off)
            parts.append(base64.b64decode(v["data"]))
            off=v["next_offset"]
        self.assertEqual(len(b"".join(parts)),info["total_bytes"])
        self.assertEqual(Image.open(io.BytesIO(b"".join(parts))).size,(512,512))
if __name__=="__main__": unittest.main()
