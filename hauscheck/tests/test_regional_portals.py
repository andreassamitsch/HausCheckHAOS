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

    def test_profile_entrypoint(self):
        c=TestClient(app)
        r=c.get("/settings/search/new")
        self.assertEqual(r.status_code,200)
        for key in ["data-search-map","8551","keinmakler.com","raiffeisen-immobilien.at","peisser-immobilien.at"]:
            self.assertIn(key,r.text)
        self.assertEqual(c.get("/settings/search").status_code,200)

if __name__=="__main__":unittest.main()
