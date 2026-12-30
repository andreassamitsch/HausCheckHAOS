import os
import re
import subprocess
import shutil
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

_TMP=tempfile.TemporaryDirectory()
os.environ["HAUSCHECK_DATA_DIR"]=_TMP.name

from app.bootstrap import app
from app import main, regional_portals as portals, parser_quality, storage
from app.parser import ParsedListing

KM_URL="https://www.keinmakler.com/provisionsfreie-privatimmobilien/8551+Wies+Haus-1234567"
RAI_URL="https://www.raiffeisen-immobilien.at/de/immobilien/kauf/8542/sankt-peter-im-sulmtal/ein-haus.0005005762"
KM_HTML="""<h1>Haus in Wies</h1><ion-icon name="location-outline"></ion-icon><b>8551 Wies</b><div itemprop="description">Grundstücksfläche ca. 800 m². HWB 138,6 kWh/m²a, fGEE 2,03.</div><ul class="info-box"><li>Haus (Kauf)</li><li>145 m<sup>2</sup> Wohnfläche</li><li>4 Zimmer</li><li>€ 299.000<meta itemprop="price" content="299000"> Kaufpreis</li></ul><img src="/api/images/picture/12/thumb?v=1">"""
RAI_HTML="""<h1>Ein gepflegtes Einfamilienhaus</h1><dl><dt>Kaufpreis</dt><dd>299.000,00 €</dd><dt>Wohnfläche</dt><dd>145,00 m²</dd><dt>Grundstücksfläche</dt><dd>2.305 m²</dd><dt>Zimmer</dt><dd>4</dd><dt>HWB</dt><dd>148,7 kWh/m²a</dd></dl>"""

class RegionalTest(unittest.TestCase):
    def test_links_scope_and_canonical(self):
        html=f'<a href="{KM_URL}?abc=1">Haus</a><a href="{KM_URL}">Haus</a><a href="{KM_URL.replace("8551","8523")}">Frauental</a>'
        self.assertEqual(portals.links(html,portals.DEFAULT_URLS[portals.KM],{"8551"})[0],[KM_URL])
        self.assertEqual(portals.identity(RAI_URL),(portals.RAI,"8542","0005005762"))
        self.assertIsNone(portals.identity(RAI_URL.replace("www.raiffeisen-immobilien.at","www.evil.at")))

    def test_detail_and_energy(self):
        p=portals.parse(KM_URL,KM_HTML)
        self.assertEqual((p.price_eur,p.living_area_m2,p.plot_area_m2,p.energy_hwb,p.energy_fgee),(299000,145,800,138.6,2.03))
        self.assertIn("/large?",p.image_urls[0])
        q=portals.parse(RAI_URL,RAI_HTML)
        self.assertEqual((q.price_eur,q.living_area_m2,q.plot_area_m2,q.energy_hwb),(299000,145,2305,148.7))
        self.assertEqual(q.location_text,"8542 sankt peter im sulmtal")

    def test_willhaben_energy_class_and_apartment(self):
        p=ParsedListing("willhaben.at","https://www.willhaben.at/example",title="Wohnung in Gasthaus Bad Schwanberg",price_eur=200000,living_area_m2=140,plot_area_m2=800,energy_hwb=1)
        parser_quality._correct_willhaben_energy(p,"<div>Energieausweis HWB Energieklasse: D Videos und Dokumente EFH 01 Expose</div>")
        self.assertIsNone(p.energy_hwb)
        self.assertEqual(main.evaluate_candidate({"min_living_area_m2":120},p)[0],"review")

    def test_profile_form_save(self):
        c=TestClient(app)
        data={"name":"Test","source_name":portals.KM,"area_ids":"8551,8552","hwb_warn":"200000","hwb_reject":"350000","max_price_eur":"420000","min_living_area_m2":"120","enabled":"0","auto_import_min_score":"0"}
        res=c.post("/settings/search/profiles",data=data,follow_redirects=False)
        self.assertEqual(res.status_code,303)
        item=next(p for p in storage.list_search_profiles() if p["name"]=="Test")
        self.assertEqual((item["source_name"],item["enabled"],item["hwb_warn"],item["hwb_reject"],item["auto_import_min_score"]),(portals.KM,0,200000,350000,0))
        url=f'/settings/search/{item["id"]}/edit'
        r=c.get(url)
        self.assertIn('200000.0',r.text)
        self.assertEqual(c.post(url,data=data,follow_redirects=False).status_code,303)
        after=storage.get_search_profile(item["id"])
        self.assertEqual((after["hwb_warn"],after["area_ids"],after["enabled"]),(200000,"8551,8552",0))

    def test_map_selection_preserves_existing_postcodes(self):
        c=TestClient(app)
        r=c.get("/settings/search/new")
        self.assertIn(r"/\b\d{4}\b/g",r.text)
        # Execute the actual rendered selector and toggle function, rather than a copy.
        selector=re.search(r"const selected=.*?;",r.text).group(0)
        start=r.text.index("function toggle(code){")
        end=r.text.index("for(const [code,name] of areas)",start)
        toggle=r.text[start:end]
        node=shutil.which("node")
        if not node:
            self.skipTest("JavaScript runtime not installed")
        script=(
            'let codes={value:"8551,8552,8544,8553,8455,8541,8542,8543,8453",dispatchEvent:()=>{}};'
            'let draw=()=>{};'
            +selector+toggle+
            'if(selected().size!==9)throw Error("Initial selection");'
            'toggle("8551");if(selected().size!==8||selected().has("8551")||!selected().has("8542"))throw Error("Remove one");'
            'toggle("8454");if(selected().size!==9||!selected().has("8454")||!selected().has("8542"))throw Error("Add one");'
            'toggle("9999");toggle("8454");if(selected().size!==9||!selected().has("9999"))throw Error("Unknown PLZ lost");'
        )
        result=subprocess.run([node,"-e",script],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_local_brokers_verified_shapes(self):
        from app import local_broker_portals as b
        koeppl="https://www.koeppl.immo/detailseite/117-einfamilienhaus/"
        overview='<article class="c-property-card"><span class="c-property-card__location-text">Eibiswald</span><h2>Familienhaus</h2>Objektart: Haus Vermarktungsart: Kauf <a href="'+koeppl+'">Details</a></article>'
        self.assertEqual(len(portals.links(overview,b.URLS[b.KOEPPL],{"8552"})[0]),1)
        self.assertEqual(portals.links(overview,b.URLS[b.KOEPPL],{"8551"})[0],[])
        detail='<section class="c-property-details"><h1>Familienhaus</h1><dl><dt>Objektart</dt><dd>Haus</dd><dt>Vermarktungsart</dt><dd>Kauf</dd><dt>Ort</dt><dd>Eibiswald</dd><dt>Kaufpreis</dt><dd>299.000 €</dd><dt>Wohnfläche</dt><dd>162 m²</dd><dt>Grundstücksgröße</dt><dd>1.223 m²</dd><dt>HWB</dt><dd>285,7 kWh/(m²a)</dd></dl></section>'
        p=portals.parse(koeppl,detail)
        self.assertEqual((p.price_eur,p.living_area_m2,p.plot_area_m2,p.energy_hwb,p.location_text),(299000,162,1223,285.7,"8552 Eibiswald"))
        sch="https://www.schilcherland-real.com/kauf/haeuser/hk578/"
        raw='<div class="entry-content"><div class="header-content"><h1>HK 578</h1>Wies</div><div class="et_pb_text_inner">Objekt HK 578</div><div class="et_pb_text_inner">Haus und Ausgedingehaus</div><div class="et_pb_text_inner">Beschreibung. Kaufpreis: € 359.000,–</div><div class="et_pb_text_inner">Wohnfläche Haus: ca. 154m² Wohnfläche Ausgedingehaus: ca. 80m²</div><div class="et_pb_text_inner">Grundstücksfläche ca. 4.200m²</div><div class="et_pb_text_inner">Kaufpreis: € 359.000,–</div><div class="et_pb_text_inner">BILDERGALERIE</div></div>'
        q=portals.parse(sch,raw)
        self.assertEqual((q.price_eur,q.living_area_m2,q.plot_area_m2,q.location_text),(359000,154,4200,"8551 Wies"))
        self.assertTrue(q.warnings)

    def test_schilcher_original_gallery_and_fallback(self):
        from app.local_broker_portals import schilcher_gallery_images
        prefix="https://www.schilcherland-real.com/wp-content/uploads/2025/06/"
        raw='<div class="entry-content"><img src="'+prefix+'logo.png"><a class="et_pb_lightbox_image" href="'+prefix+'IMG_8211.jpg"><img src="'+prefix+'IMG_8211.jpg"></a><div class="et_pb_gallery_image"><a href="'+prefix+'IMG_8219.jpg"><img src="'+prefix+'IMG_8219-400x284.jpg"></a></div><div class="et_pb_gallery_image"><img src="'+prefix+'IMG_8218-400x284.jpg"></div><div class="et_pb_gallery_image"><img src="'+prefix+'logo.png"></div></div>'
        result=schilcher_gallery_images(raw)
        self.assertEqual(list(result),[prefix+"IMG_8211.jpg",prefix+"IMG_8219.jpg",prefix+"IMG_8218-400x284.jpg"])
        self.assertEqual(result[prefix+"IMG_8219.jpg"],prefix+"IMG_8219-400x284.jpg")
        self.assertIsNone(result[prefix+"IMG_8218-400x284.jpg"])
        raw='<div class="entry-content"><div class="header-content"><h1>HK 527</h1>Bad Schwanberg</div><div class="et_pb_text_inner">Objekt HK 527</div><div class="et_pb_text_inner">Gründerzeitvilla</div><div class="et_pb_text_inner">Das Grundstück hat eine Fläche von ca. 558m². Energieausweis: HWB: 226 fGEE: 2,64 Kaufpreis: € 219.000,–</div><div class="et_pb_text_inner">Wohnfläche ca. 196,20m²</div><div class="et_pb_text_inner">Kaufpreis: € 219.000,–</div><div class="et_pb_text_inner">BILDERGALERIE</div></div>'
        p=portals.parse("https://www.schilcherland-real.com/kauf/haeuser/hk-527/",raw)
        self.assertEqual((p.price_eur,p.living_area_m2,p.plot_area_m2,p.energy_hwb,p.energy_fgee),(219000,196.2,558,226,2.64))

    def test_confirmed_schilcher_thumbnail_download_only(self):
        import asyncio
        import httpx
        from io import BytesIO
        from PIL import Image
        from app.local_broker_portals import confirmed_schilcher_gallery
        from app import search_performance
        prefix="https://www.schilcherland-real.com/wp-content/uploads/2025/06/"
        original=prefix+"IMG_8219.jpg"
        thumb=prefix+"IMG_8219-400x284.jpg"
        unrelated=prefix+"outside-400x284.jpg"
        house=storage.create_house({"title":"Gallery regression"})
        hid=house["id"]
        path=storage.project_dir(hid)/"html"/"gallery.html"
        path.write_text('<div class="entry-content"><div class="et_pb_gallery_image"><a href="'+original+'"><img src="'+thumb+'"></a></div><img src="'+unrelated+'"></div>')
        source=storage.create_source(hid,{"source_name":"schilcherland-real.com","source_url":"https://www.schilcherland-real.com/kauf/haeuser/hk-547/","raw_html_path":str(path)})
        first=storage.add_media(hid,{"source_id":source["id"],"kind":"image","original_url":original})
        second=storage.add_media(hid,{"source_id":source["id"],"kind":"image","original_url":unrelated})
        self.assertEqual(confirmed_schilcher_gallery(hid,first),{original:thumb})
        self.assertFalse(confirmed_schilcher_gallery("other",first))
        data=BytesIO();Image.new("RGB",(400,284),"blue").save(data,"JPEG");blob=data.getvalue()
        real_client=httpx.AsyncClient
        calls=[]
        def handler(req):
            calls.append(str(req.url))
            if str(req.url)==original:return httpx.Response(404,request=req)
            return httpx.Response(200,content=blob,headers={"content-type":"image/jpeg"},request=req)
        with patch.object(httpx,"AsyncClient",side_effect=lambda *a,**kw:real_client(*a,transport=httpx.MockTransport(handler),**kw)):
            asyncio.run(search_performance._ORIGINAL_MEDIA_DOWNLOAD(hid))
        self.assertEqual(calls[calls.index(original)+1],thumb)
        self.assertEqual(storage.get_media(first["id"])["download_status"],"downloaded")
        self.assertEqual(storage.get_media(second["id"])["download_status"],"skipped")

    def test_sreal_resch_schmuck_real_detail_shapes(self):
        from app import local_broker_portals as b
        sreal="https://www.sreal.at/de/immobilie/961-36077/idyllisches-anwesen"
        raw='<main><h3 class="font-weight-bold">Idyllisches Anwesen</h3><ul><li>Haus</li><li>961/36077</li><li>8552 Eibiswald</li></ul><ul class="realty-detail-main-data"><li>Wohnfläche 120 m<sup>2</sup></li><li>Grundfläche 4.455 m<sup>2</sup></li><li>Kaufpreis 290.000,00 €</li></ul><div class="realty-detail-features">Heizwärmebedarf 195 kWh/m2 a</div><div class="realty-detail-description">Haus und Garten</div></main>'
        p=portals.parse(sreal,raw)
        self.assertEqual((p.price_eur,p.living_area_m2,p.plot_area_m2,p.location_text,p.energy_hwb),(290000,120,4455,"8552 Eibiswald",195))
        resch="https://immoresch.at/objekte/modernes-einfamilienhaus-bungalow-in-wies-haus-1/"
        detail='<article><h1>Einfamilienhaus in Wies</h1>Objektnummer 65 Wohnfläche ca. 143 m² Grundstücksfläche 735 m² Belagsfertig kaufen € 420.000,- Schlüsselfertig kaufen € 450.000,-</article>'
        q=portals.parse(resch,detail)
        self.assertEqual((q.price_eur,q.living_area_m2,q.plot_area_m2,q.location_text),(None,143,735,"8551 wies"))
        self.assertTrue(q.warnings)
        self.assertEqual(portals.canonical(resch),resch.rstrip("/"))
        sch="https://www.schmuck-immobilien.at/immobilien-1/Ein-oder-zweifamilienhaus-grosser-garten"
        detail='<main><h1>Familienhaus</h1>Ruhige Wohnlage in Haselbach bei Eibiswald. Einrichtungsvorschläge wurden KI generiert.<img class="figure-img img-fluid" src="https://example.com/ChatGPT.png"><div><h4>Details</h4>Objekttyp Einfamilienhaus Wohnfläche ca. 160m2 Grundfläche ca. 1300m2 HWB 138,1 D</div>Kaufpreis auf Anfrage</main>'
        q=portals.parse(sch,detail)
        self.assertEqual((q.price_eur,q.living_area_m2,q.plot_area_m2,q.location_text,q.energy_hwb),(None,160,1300,"8552 eibiswald",138.1))
        self.assertFalse(q.image_urls)
        self.assertTrue(q.warnings)
        overview='<a class="real-estate-item-link" href="'+sch+'">Kauf Einfamilienhaus VERKAUFT</a>'
        self.assertEqual(portals.links(overview,b.URLS[b.SCHMUCK],{"8552"})[0],[])

    def test_willhaben_dynamic_offer_count_not_semantic(self):
        import json
        from app.analysis_request_guard import _semantic_listing
        def content(description,price=299000,source="willhaben.at"):
            return _semantic_listing(json.dumps({"house":{"price_eur":price},"sources":[{"source_name":source,"description":description}]}).encode())
        a="Wählen Sie aus 114.566 Angeboten"
        b="Wählen Sie aus 114.572 Angeboten"
        self.assertEqual(content(a),content(b))
        self.assertNotEqual(content(a),content(b+" Jetzt saniert"))
        self.assertNotEqual(content(a),content(b,250000))
        self.assertNotEqual(content(a,source="koeppl.immo"),content(b,source="koeppl.immo"))

    def test_profile_entrypoint(self):
        c=TestClient(app)
        r=c.get("/settings/search/new")
        self.assertEqual(r.status_code,200)
        for key in ["data-search-map","8551","keinmakler.com","raiffeisen-immobilien.at","peisser-immobilien.at"]:
            self.assertIn(key,r.text)
        self.assertEqual(c.get("/settings/search").status_code,200)

if __name__=="__main__":unittest.main()
