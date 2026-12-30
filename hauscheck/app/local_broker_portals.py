"""Public regional broker pages. Explicit sale/category and property-local location only."""
import re
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from app.parser import ParsedListing, add_evidence

KOEPPL="koeppl.immo"
SCHILCHER="schilcherland-real.com"
SREAL="sreal.at"
RESCH="immoresch.at"
SCHMUCK="schmuck-immobilien.at"
SREAL_LB="https://www.sreal.at/de/haeuser-kauf-leibnitz-steiermark/angebot/505"
NAMES={SREAL:"s REAL Immobilien",RESCH:"Immobilien Resch",SCHMUCK:"Schmuck Immobilien",KOEPPL:"Köppl Immobilien",SCHILCHER:"Schilcherland Real"}
URLS={SREAL:"https://www.sreal.at/de/haeuser-kauf-deutschlandsberg-steiermark/angebot/243",RESCH:"https://immoresch.at/immobilien/haus/",SCHMUCK:"https://www.schmuck-immobilien.at/objekte",KOEPPL:"https://www.koeppl.immo/immobilien/kaufen/",SCHILCHER:"https://www.schilcherland-real.com/kauf/haeuser/"}
# Municipality anchors: no inference from broker address or general description.
PLZ={"wies":"8551","eibiswald":"8552","pölfing brunn":"8544","bad schwanberg":"8541","schwanberg":"8541","st oswald ob eibiswald":"8553","soboth":"8553","oberhaag":"8455","st peter im sulmtal":"8542","sankt peter im sulmtal":"8542","st martin im sulmtal":"8543","sankt martin im sulmtal":"8543","st johann im saggautal":"8453","sankt johann im saggautal":"8453","arnfels":"8454","gleinstätten":"8443","frauental":"8523","deutschlandsberg":"8530","bad gams":"8524","gamlitz":"8462","groß st florian":"8522"}

def norm(s):return re.sub(r"\s+"," ",re.sub(r"[-./]+"," ",s.casefold())).strip()
def postcode(s):
    m=re.match(r"^\s*(\d{4})\b",s)
    return m[1] if m else PLZ.get(norm(s))
def objid(source,path):
    if source in (SREAL,RESCH,SCHMUCK):
        pattern={SREAL:r"/de/immobilie/(\d+-\d+)/[^/]+/?",RESCH:r"/objekte/([^/]+)/?",SCHMUCK:r"/immobilien-1/([^/]+)/?"}[source]
        m=re.fullmatch(pattern,path)
        return m[1].casefold() if m else None
    m=re.fullmatch(r"/detailseite/(\d+)-[^/]+/?",path) if source==KOEPPL else re.fullmatch(r"/kauf/haeuser/hk-?(\d+)/?",path,re.I)
    return m[1] if m else None

def cards(source,soup,url):
    if source in (SREAL,RESCH,SCHMUCK):
        selector={SREAL:".realty-item-container.buyable a[href]",RESCH:"article.objekttyp-haus h3 a[href]",SCHMUCK:"a.real-estate-item-link[href]"}[source]
        for a in soup.select(selector):
            txt=a.get_text(" ",strip=True)
            if source==SCHMUCK and (not re.match(r"Kauf (?:Einfamilienhaus|Wohnhaus|Zweifamilienhaus|Reihenhaus|Doppelhaushälfte)\b",txt,re.I) or re.search(r"\bVERKAUFT\b|KAUFANGEBOT liegt vor",txt,re.I)):continue
            target=urljoin(url,a["href"])
            if objid(source,urlsplit(target).path):yield target,None
        return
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

def schilcher_gallery_images(html):
    """Property gallery/lightbox only: original link first, real thumbnail fallback."""
    soup=html if hasattr(html,"select") else BeautifulSoup(html,"html.parser")
    result={}
    def safe(raw):
        if not raw:return None
        u=urlsplit(urljoin(URLS[SCHILCHER],raw))
        if (u.hostname or "").removeprefix("www.")!=SCHILCHER or not u.path.startswith("/wp-content/uploads/"):return None
        if not re.search(r"\.(?:jpe?g|png|webp)$",u.path,re.I):return None
        if re.search(r"(?:logo|placeholder|icon|avatar|dummy|spinner|banner)",u.path,re.I):return None
        return u.geturl()
    # Cover (lightbox) before gallery; gallery links are the actual originals.
    for img in soup.select(".entry-content a.et_pb_lightbox_image img, .entry-content .et_pb_gallery_image img, .entry-content .et_pb_gallery img"):
        a=img.find_parent("a",href=True)
        thumb=safe(img.get("src") or img.get("data-src"))
        original=safe(a.get("href")) if a else None
        if not original:
            choices=[]
            for item in str(img.get("srcset") or "").split(","):
                parts=item.strip().split()
                if parts and safe(parts[0]):
                    size=int(parts[1][:-1]) if len(parts)>1 and re.fullmatch(r"\d+w",parts[1]) else 0
                    choices.append((size,safe(parts[0])))
            if choices:original=max(choices)[1]
        preferred=original or thumb
        if preferred:
            fallback=thumb if thumb and thumb!=preferred else None
            if preferred not in result or (not result[preferred] and fallback):result[preferred]=fallback
    return result


def confirmed_schilcher_gallery(house_id,item):
    """Verify fallback provenance from saved listing HTML, never merely a URL pattern."""
    from pathlib import Path
    from app.storage import get_source,project_dir
    try:
        source=get_source(str(item.get("source_id") or ""))
        if not source or source.get("source_name")!=SCHILCHER or source.get("house_id")!=house_id:return {}
        if urlsplit(str(source.get("source_url") or "")).hostname not in {SCHILCHER,"www."+SCHILCHER}:return {}
        path=Path(str(source.get("raw_html_path") or "")).resolve()
        path.relative_to(project_dir(house_id).resolve())
        return schilcher_gallery_images(path.read_text(encoding="utf-8"))
    except (OSError,ValueError,TypeError):return {}


def parse(source,url,html,ident,number,label_number):
    s=BeautifulSoup(html,"html.parser")
    if source in (SREAL,RESCH,SCHMUCK):
        return parse_extra(source,url,s,ident,number,label_number)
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
        if plot is None:
            plot=label_number(desc,r"(?:Grundstücksfläche|Grundfläche|Grundstück hat eine Fläche von)","m²")
        rooms=label_number(facts,r"(?:Anzahl Zimmer|Zimmer)")
        # Multiple units may each have their own certificate; never attach guesthouse values to the main home.
        multi=bool(re.search(r"Gästehaus|Ausgedingehaus|zwei Wohnhäuser|mehrere Wohneinheiten",name+" "+desc,re.I))
        hwb=None if multi else label_number(desc,r"\bHWB",r"kWh")
        if hwb is None and not multi:
            v=label_number(desc,r"Energieausweis\s*:\s*HWB",r"(?=fGEE\b|kWh)")
            if v is not None and 0<v<1000:hwb=v
        fgee=None if multi else label_number(desc,r"\bfGEE")
        images=list(schilcher_gallery_images(s))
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

def explicit_locality(text):
    # Only an unambiguous placement phrase, not general mention of neighboring towns.
    hits=[]
    for city,code in PLZ.items():
        pattern=r"\b(?:in|bei|Ortschaft)\s+"+re.escape(city)+r"\b"
        if re.search(pattern,norm(text)):hits.append((city,code))
    codes={code for city,code in hits}
    if len(codes)==1:return next(iter(codes))+" "+hits[0][0]
    return ""

def parse_extra(source,url,s,ident,number,label_number):
    main=s.select_one("main")
    price=living=plot=rooms=hwb=fgee=heating=None
    warnings=[];images=[];loc=""
    if source==SREAL:
        title=main.select_one("h3.font-weight-bold") if main else None
        facts=main.select_one(".realty-detail-main-data") if main else None
        descnode=main.select_one(".realty-detail-description") if main else None
        if not title or not facts or not descnode:raise ValueError("Keine bestätigten s REAL-Objektdetails")
        name=title.get_text(" ",strip=True);desc=descnode.get_text(" ",strip=True)
        li=[x.get_text(" ",strip=True) for x in main.select("li")]
        loc=next((x for x in li if re.fullmatch(r"[1-9]\d{3} [\w .äöüÄÖÜß-]+",x)),"")
        if "Haus" not in li:raise ValueError("Kein s REAL-Hausangebot")
        text=re.sub(r"\s+"," ",facts.get_text(" ",strip=True)).replace("m 2","m²")
        price=label_number(text,"Kaufpreis","€")
        if price is None and "Kaufpreis" not in text:raise ValueError("Kein s REAL-Kaufangebot")
        living=label_number(text,"Wohnfläche","m²")
        plot=label_number(text,"Grundfläche","m²")
        features=main.select_one(".realty-detail-features")
        ft=re.sub(r"\s+"," ",features.get_text(" ",strip=True)) if features else ""
        hwb=label_number(ft,"Heizwärmebedarf","kWh")
        fgee=label_number(ft,"fGEE")
        rooms=label_number(text,"Zimmer")
        images=[x["src"] for x in main.select('img[src*="storage.justimmo.at/"]')]
    elif source==RESCH:
        title=s.select_one("article h1")
        article=title.find_parent("article") if title else None
        if not title or not article:raise ValueError("Keine bestätigten Resch-Objektdetails")
        name=title.get_text(" ",strip=True);desc=article.get_text(" ",strip=True).split("Wichtige Links")[0]
        if not re.search(r"Objektnummer",desc):raise ValueError("Keine Objektangaben")
        loc=explicit_locality(name)
        living=label_number(desc,"Wohnfläche","m²")
        plot=label_number(desc,"Grundstücksfläche","m²")
        rooms=label_number(desc,"Zimmer")
        values=re.findall(r"€\s*([\d.,]+)",desc)
        distinct={number(x.rstrip(",.")) for x in values}
        if len(distinct)==1:price=distinct.pop()
        else:warnings.append("Mehrere Ausbaustufen/Preise oder unklarer Kaufpreis")
        images=[x["src"] for x in article.select('img[src*="/wp-content/uploads/"]')]
        if not re.search(r"(?:Haus|Bungalow)",name,re.I):raise ValueError("Kein Hausangebot")
        if re.search(r"Wohnung|Rohbau|Neubauprojekt",name,re.I):warnings.append("Wohnung/Mischnutzung/Projekt: manuelle Prüfung")
    else:
        title=main.select_one("h1") if main else None
        h=next((x for x in main.select("h4") if x.get_text(strip=True)=="Details"),None) if main else None
        if not title or not h:raise ValueError("Keine bestätigten Schmuck-Objektdetails")
        name=title.get_text(" ",strip=True)
        if re.search(r"\bVERKAUFT\b|KAUFANGEBOT liegt vor",name,re.I):raise ValueError("Verkauft oder Kaufangebot vorliegend")
        text=main.get_text(" ",strip=True)
        desc=text.split("Details Objekttyp")[0]
        facts=h.parent.get_text(" ",strip=True)
        if not re.search(r"Objekttyp (?:Einfamilienhaus|Wohnhaus|Zweifamilienhaus|Reihenhaus|Doppelhaushälfte)",facts,re.I):raise ValueError("Kein Haus-Kaufangebot")
        loc=explicit_locality(name+" "+desc)
        living=label_number(facts,"Wohnfläche",r"m(?:²|2)")
        plot=label_number(facts,"Grundfläche",r"m(?:²|2)")
        rooms=label_number(facts,"Zimmer")
        hwb=label_number(facts,"HWB")
        price=label_number(text,"Kaufpreis",r"€")
        images=[x["src"] for x in main.select("img.figure-img.img-fluid[src]") if not re.search(r"ChatGPT|KI[-_ ]?generiert",x["src"],re.I)]
        if "KI generiert" in desc:warnings.append("Visualisierungen: Bestand und Musterbilder manuell prüfen.")
    if not loc:warnings.append("Objekt-PLZ nicht verlässlich ermittelt")
    if not price or not living:warnings.append("Preis/Wohnfläche nicht sicher erkannt")
    p=ParsedListing(source,url,ident,name,desc,int(price) if price else None,living,plot,rooms,loc,"municipality_only")
    p.energy_hwb=hwb;p.energy_fgee=fgee;p.heating=heating;p.image_urls=list(dict.fromkeys(images));p.warnings.extend(warnings)
    if re.search(r"Gästehaus|Ausgedingehaus|Geschäftshaus|Zinshaus|Werkstattgebäude|zwei Wohnhäuser|mehrere Wohneinheiten",name+" "+desc,re.I):p.warnings.append("Mehrere Einheiten oder Mischnutzung: manuelle Prüfung.")
    for key in ("price_eur","living_area_m2","plot_area_m2","rooms","energy_hwb","energy_fgee"):
        v=getattr(p,key)
        if v is not None:add_evidence(p,key,v,"Makler-Objektdetail",str(v),"derived")
    return p
