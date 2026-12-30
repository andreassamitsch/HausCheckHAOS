"""Public regional broker pages. Explicit sale/category and property-local location only."""
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from app.parser import ParsedListing, add_evidence

KOEPPL="koeppl.immo"
SCHILCHER="schilcherland-real.com"
NAMES={KOEPPL:"Köppl Immobilien",SCHILCHER:"Schilcherland Real"}
URLS={KOEPPL:"https://www.koeppl.immo/immobilien/kaufen/",SCHILCHER:"https://www.schilcherland-real.com/kauf/haeuser/"}
# Municipality anchors: no inference from broker address or general description.
PLZ={"wies":"8551","eibiswald":"8552","pölfing brunn":"8544","bad schwanberg":"8541","schwanberg":"8541","st oswald ob eibiswald":"8553","soboth":"8553","oberhaag":"8455","st peter im sulmtal":"8542","sankt peter im sulmtal":"8542","st martin im sulmtal":"8543","sankt martin im sulmtal":"8543","st johann im saggautal":"8453","sankt johann im saggautal":"8453","arnfels":"8454","gleinstätten":"8443","frauental":"8523","deutschlandsberg":"8530","bad gams":"8524","gamlitz":"8462","groß st florian":"8522"}

def norm(s):return re.sub(r"\s+"," ",re.sub(r"[-./]+"," ",s.casefold())).strip()
def postcode(s):
    m=re.match(r"^\s*(\d{4})\b",s)
    return m[1] if m else PLZ.get(norm(s))
def objid(source,path):
    m=re.fullmatch(r"/detailseite/(\d+)-[^/]+/?",path) if source==KOEPPL else re.fullmatch(r"/kauf/haeuser/hk-?(\d+)/?",path,re.I)
    return m[1] if m else None

def cards(source,soup,url):
    for card in soup.select("article.c-property-card" if source==KOEPPL else ".et_pb_row"):
        a=next((x for x in card.select("a[href]") if objid(source,urlsplit(urljoin(url,x['href'])).path)),None)
        if not a:continue
        txt=card.get_text(" ",strip=True)
        if source==KOEPPL:
            loc=card.select_one(".c-property-card__location-text")
            if not loc or not re.search(r"Objektart:\s*Haus\b",txt) or not re.search(r"Vermarktungsart:\s*Kauf\b",txt):continue
            city=loc.get_text(" ",strip=True)
        else:
            h=card.select_one("h2")
            if not h:continue
            city=re.split(r"/\s*HK",h.get_text(" ",strip=True),flags=re.I)[0].strip()
        target=urljoin(url,a["href"])
        yield target,postcode(city)

def parse(source,url,html,ident,number,label_number):
    s=BeautifulSoup(html,"html.parser")
    if source==KOEPPL:
        detail=s.select_one(".c-property-details")
        title=detail.select_one("h1") if detail else None
        if not title:raise ValueError("Keine bestätigten Köppl-Objektdetails")
        d={}
        for dt in detail.select("dt"):
            dd=dt.find_next_sibling("dd")
            if dd:d[dt.get_text(" ",strip=True).rstrip(":")]=dd.get_text(" ",strip=True)
        if d.get("Objektart")!="Haus" or d.get("Vermarktungsart")!="Kauf":raise ValueError("Kein Haus-Kaufangebot")
        city=d.get("Ort","")
        def val(key): 
            m=re.match(r"\s*([\d.,]+)",d.get(key,""))
            return number(m[1].rstrip(",.")) if m else None
        name=title.get_text(" ",strip=True)
        desc=detail.select_one(".c-property-tabs__content.--tab-0")
        desc=desc.get_text(" ",strip=True) if desc else name
        price,living,plot,rooms,hwb,fgee=[val(x) for x in ("Kaufpreis","Wohnfläche","Grundstücksgröße","Anzahl Zimmer","HWB","fGEE")]
        images=[x["src"] for x in detail.select("img.c-property-details__gallery-image[src]")]
        heating=d.get("Befeuerung")
    else:
        detail=s.select_one(".entry-content")
        header=detail.select_one(".header-content") if detail else None
        if not header:raise ValueError("Keine bestätigten Schilcherland-Objektdetails")
        city=re.sub(r"^HK\s*\d+\s*","",header.get_text(" ",strip=True),flags=re.I).strip()
        blocks=[x.get_text(" ",strip=True) for x in detail.select(".et_pb_text_inner")]
        if len(blocks)<3:raise ValueError("Objektbeschreibung fehlt")
        name=blocks[1]
        desc=blocks[2]
        facts=" ".join(blocks[3:blocks.index("BILDERGALERIE") if "BILDERGALERIE" in blocks else 6])
        m=re.search(r"(?:Kaufpreis|Verkaufspreis)\s*[:–-]?\s*€\s*([\d.,]+)",facts+" "+desc,re.I)
        price=number(m[1].rstrip(",.")) if m else None
        living=label_number(facts,r"Wohn(?:nutz)?fläche(?:\s+(?:Haus|Haupthaus))?","m²")
        plot=label_number(facts,r"(?:Grundstücksfläche|Grundfläche)","m²")
        rooms=label_number(facts,r"(?:Anzahl Zimmer|Zimmer)")
        # Multiple units may each have their own certificate; never attach guesthouse values to the main home.
        multi=bool(re.search(r"Gästehaus|Ausgedingehaus|zwei Wohnhäuser|mehrere Wohneinheiten",name+" "+desc,re.I))
        hwb=None if multi else label_number(desc,r"\bHWB",r"kWh")
        fgee=None if multi else label_number(desc,r"\bfGEE")
        images=[x["src"] for x in detail.select(".et_pb_gallery img[src]") if "/wp-content/uploads/" in x["src"]]
        heating=None
    code=postcode(city)
    p=ParsedListing(source,url,ident,name,desc,int(price) if price else None,living,plot,rooms,(code+" " if code else "")+city,"municipality_only")
    p.energy_hwb=hwb;p.energy_fgee=fgee;p.heating=heating;p.image_urls=list(dict.fromkeys(images))
    if not code:p.warnings.append("PLZ nicht verlässlich aus Objektlage erkannt")
    if not price or not living:p.warnings.append("Preis/Wohnfläche nicht sicher erkannt")
    if re.search(r"Gästehaus|Ausgedingehaus|Geschäftshaus|Zinshaus|Werkstattgebäude|zwei Wohnhäuser|mehrere Wohneinheiten",name+" "+desc,re.I):
        p.warnings.append("Mehrere Einheiten oder Mischnutzung: Wohnfläche manuell prüfen.")
    for key in ("price_eur","living_area_m2","plot_area_m2","rooms","energy_hwb","energy_fgee","heating"):
        v=getattr(p,key)
        if v is not None:add_evidence(p,key,v,"Makler-Objektdetail",str(v),"derived")
    return p
