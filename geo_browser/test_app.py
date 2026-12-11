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
class TestBrowser(unittest.TestCase):
    def test_allowed(self):
        from maps_browser import allowed
        self.assertTrue(allowed("https://www.google.com/maps/"))
        self.assertTrue(allowed("https://streetviewpixels-pa.googleapis.com/test"))
        for url in ["http://www.google.com/","https://www.google.com.evil.example/","https://127.0.0.1/","https://www.google.com:8123/","https://user@www.google.com/"]:
            self.assertFalse(allowed(url))
    def test_url(self):
        from maps_browser import maps_url
        u=maps_url(46.695,15.28,90,0,80,"street")
        self.assertIn("map_action=pano",u)
        self.assertIn("heading=90",u)
        self.assertIn("basemap=satellite",maps_url(46.695,15.28,0,0,80,"satellite"))
    def test_consent_filter_and_storage(self):
        import tempfile
        from pathlib import Path
        import maps_browser as m
        good={"name":"SOCS","domain":".google.com","value":"test","secure":True,"expires":-1,"path":"/"}
        bad=[dict(good,name="SID"),dict(good,domain=".google.com.evil.example"),dict(good,secure=False),dict(good,expires=1)]
        with tempfile.TemporaryDirectory() as d:
            with patch.object(m,"CONSENT_FILE",Path(d)/"consent.json"):
                self.assertEqual(m.load_consent(),[])
                self.assertTrue(m.save_consent([good]+bad))
                self.assertEqual(m.load_consent(),[good])
                self.assertEqual(m.CONSENT_FILE.stat().st_mode & 0o777,0o600)
    def test_consent_host(self):
        from maps_browser import consent_host
        self.assertTrue(consent_host("https://consent.google.com/m"))
        self.assertFalse(consent_host("https://www.google.com/maps/"))
        self.assertFalse(consent_host("https://consent.google.com.evil.example/m"))
    def test_coverage_url(self):
        from maps_browser import maps_url
        self.assertIn("basemap=roadmap",maps_url(46.695,15.28,0,0,80,"coverage"))
    def test_coverage_status(self):
        from unittest.mock import MagicMock
        from maps_browser import view_status
        page=MagicMock()
        page.url="https://www.google.com/maps/"
        page.get_by_text.return_value.first.is_visible.return_value=True
        self.assertEqual(view_status(page,"street"),"no_street_view")
        page.get_by_text.return_value.first.is_visible.return_value=False
        self.assertEqual(view_status(page,"coverage",True),"coverage_control_clicked")
        self.assertEqual(view_status(page,"coverage",False),"coverage_control_unavailable")
        self.assertEqual(view_status(page,"coverage",True,True),"street_view_unverified")
    def test_preview(self):
        info=app.remember(Image.new("RGB",(1100,740),"green"),{})
        p=app.preview(info["image_id"])
        self.assertEqual(p["original_width"],1100)
        self.assertLessEqual(len(base64.b64decode(p["data"])),18000)
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(p["data"]))).size,(p["width"],p["height"]))
    def test_render_status(self):
        from maps_browser import blank_viewport, render_status
        b=io.BytesIO()
        Image.new("RGB",(1100,740),"black").save(b,"JPEG")
        raw=b.getvalue()
        self.assertTrue(blank_viewport(raw))
        self.assertEqual(render_status(raw,"no_street_view",True),"no_street_view")
        self.assertEqual(render_status(raw,"street_view_unverified",True),"street_view_blank")
        b=io.BytesIO()
        Image.new("RGB",(1100,740),"green").save(b,"JPEG")
        self.assertFalse(blank_viewport(b.getvalue()))
        self.assertEqual(render_status(b.getvalue(),"no_street_view",True),"street_view_visible_unverified")
    def test_pano_url_and_provider_status(self):
        from maps_browser import maps_url, provider_status
        self.assertIn("pano=example-123",maps_url(46.695,15.28,0,0,80,"street","example-123"))
        b=io.BytesIO()
        Image.new("RGB",(1100,740),"black").save(b,"JPEG")
        raw=b.getvalue()
        self.assertEqual(provider_status(raw,"no_street_view",True,{("streetviewpixels-pa.clients6.google.com",403):1}),"provider_access_denied")
        self.assertEqual(provider_status(raw,"no_street_view",True,{("www.google.com",500):1}),"provider_error")
        self.assertEqual(provider_status(raw,"no_street_view",True,{}),"no_street_view")
    def test_cadastre_point(self):
        with patch.object(app,"bounded_get",return_value=b'{"parcel":{"area":1461,"owner":"excluded"}}') as get:
            r=app.cadastre_point(47.0,15.0)
        self.assertEqual(r["data"]["parcel"]["area"],1461)
        self.assertNotIn("owner",r["data"]["parcel"])
        self.assertEqual(get.call_args.args[1]["center"],"15.00000000,47.00000000")
    def test_cadastre_wms(self):
        with patch.object(app,"bounded_get",return_value=b'{"features":[]}') as get:
            r=app.cadastre_wms(47.0,15.0)
        self.assertEqual(r["data"]["features"],[])
        self.assertEqual(get.call_args.args[1]["query_layers"],"DKM_GST")
    def test_cadastre_bad_response(self):
        with patch.object(app,"bounded_get",return_value=b'<html>error</html>'):
            with self.assertRaises(HTTPException): app.cadastre_point(47.0,15.0)
    def test_cadastre_parcel(self):
        with patch.object(app,"bounded_get",return_value=b'{"properties":{"nutzungen":[{"fl":1000},{"fl":461}]}}') as get:
            r=app.cadastre_parcel("61112","640/3")
        self.assertEqual(r["area_from_uses_m2"],1461)
        self.assertEqual(get.call_args.args[0],"https://kataster.bev.gv.at/api/gst/61112/640/3/")
    def test_area_search(self):
        def fake_point(lat,lng):
            return {"data":{"features":[{"properties":{"gst":{"gnr":"640/3" if lat>=47 else "640/4","kgez":"61112"}}}]}}
        def fake_summary(kg,gnr):
            return {"kg":kg,"gnr":gnr,"area_m2":1461 if gnr=="640/4" else 1500,"building_area_m2":100,"source":"test"},False
        with patch.object(app,"cadastre_point",side_effect=fake_point),patch.object(app,"parcel_summary",side_effect=fake_summary):
            r=app.cadastre_search_area(47,15,1461,60,30,10,0,8,True)
        self.assertEqual(r["processed_sample_points"],8)
        self.assertEqual(r["next_offset"],8)
        self.assertEqual(len(r["candidates"]),2)
        self.assertTrue(r["candidates"][0]["exact_match"])
        self.assertEqual(r["candidates"][0]["gnr"],"640/4")
        self.assertEqual(app.area_samples(60,30)[0],(0,0))
    def test_area_search_failure(self):
        with patch.object(app,"cadastre_point",side_effect=HTTPException(502,"provider down")):
            r=app.cadastre_search_area(47,15,1461,25,25,10,0,5,True)
        self.assertEqual(len(r["errors"]),5)
        self.assertEqual(r["candidates"],[])
        self.assertIsNone(r["next_offset"])
if __name__=="__main__": unittest.main()
