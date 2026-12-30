"""Public regional property connectors; keep failed/incomplete scans distinct from offline adverts."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit, unquote, urlencode, parse_qsl
from bs4 import BeautifulSoup
from fastapi import HTTPException

from app.parser import ParsedListing, add_evidence
from app import local_broker_portals as brokers

KM = "keinmakler.com"
RAI = "raiffeisen-immobilien.at"
NAMES = {KM: "Keinmakler · Privat", RAI: "Raiffeisen Immobilien", **brokers.NAMES}
DEFAULT_URLS = {
    **brokers.URLS,
    KM: "https://www.keinmakler.com/Haus%20(Kauf)",
    RAI: "https://www.raiffeisen-immobilien.at/de/immobilien?company=raiffeisen-immobilien-steiermark&category%5B0%5D=house&sales_type=buy",
}
KM_PATH = re.compile(r"^/provisionsfreie-privatimmobilien/(\d{4})[+\-].+-(\d+)$")
RAI_PATH = re.compile(r"^/de/immobilien/kauf/(\d{4})/[^/]+/[^/]+\.(\d{8,})/?$")

def provider(url):
    p = urlsplit(url)
    h = (p.hostname or "").lower().removeprefix("www.")
    return h if p.scheme in ("https", "http") and h in NAMES and not p.username and not p.password else None

def identity(url):
    source = provider(url)
    if not source:
        return None
    p = urlsplit(url)
    if source in brokers.NAMES:
        obj=brokers.objid(source,unquote(p.path))
        return (source,"",obj) if obj else None
    m = (KM_PATH if source == KM else RAI_PATH).fullmatch(unquote(p.path))
    return (source, m[1], m[2]) if m else None

def canonical(url):
    p = urlsplit(url)
    host=urlsplit(brokers.URLS[provider(url)]).netloc if provider(url) in brokers.NAMES else "www."+str(provider(url))
    return f"https://{host}{p.path.rstrip('/')}" if identity(url) else url

def links(html, url, areas):
    soup = BeautifulSoup(html, "html.parser")
    result = {}
    all_details = set()
    if provider(url) in brokers.NAMES:
        entries=list(brokers.cards(provider(url),soup,url))
        # Non-house cards still prove the list was loaded, avoiding false errors.
        count=len({identity(urljoin(url,a["href"])) for a in soup.select("a[href]") if identity(urljoin(url,a["href"]))})
        return list(dict.fromkeys(canonical(t) for t,code in entries if code in areas or (code is None and provider(url) in {brokers.SREAL,brokers.RESCH,brokers.SCHMUCK}))),count
    for a in soup.select("a[href]"):
        target = urljoin(url, a["href"])
        key = identity(target)
        if key and key[0] == provider(url):
            all_details.add(key)
            if key[1] in areas:
                result.setdefault((key[0], key[2]), canonical(target))
    return list(result.values()), len(all_details)

def number(s):
    if not s:
        return None
    t = str(s).replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None

def label_number(text, label, unit=""):
    m = re.search(rf"(?:{label})\s*[:–-]?\s*(?:ca\.\s*)?([\d.,]+)\s*{unit}", text, re.I)
    return number(m[1]) if m else None

def parse(url, html):
    ident = identity(url)
    if not ident:
        raise ValueError("Keine bestätigte Objekt-URL")
    source, postcode, object_id = ident
    if source in brokers.NAMES:return brokers.parse(source,canonical(url),html,object_id,number,label_number)
    s = BeautifulSoup(html, "html.parser")
    h = s.select_one("h1")
    if not h:
        raise ValueError("Objektdetails fehlen")
    title = h.get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", s.get_text(" ", strip=True)).replace("m 2", "m²")
    if re.search(r"^\s*(?:404|Oops!|Zugriff verweigert)", title, re.I):
        raise ValueError("Objektdetails nicht erreichbar")
    if source == KM and not re.search(r"Haus\s*\(Kauf\)", text, re.I):
        raise ValueError("Keine Haus-Kaufanzeige")
    if source == RAI and not re.search(r"\b(?:Haus|Einfamilienhaus|Mehrfamilienhaus|Wohnhaus|Bungalow|Reihenhaus|Doppelhaushälfte|Villa|Zweifamilienhaus)\b", title+" "+text, re.I):
        raise ValueError("Keine Haus-Kaufanzeige")
    # Price and area must be tied to a visible label, never a fee or Nutzfläche.
    if source == KM:
        box=s.select_one(".info-box")
        facts_text=re.sub(r"\s+", " ", box.get_text(" ",strip=True)).replace("m 2","m²") if box else text
        def before(label, unit=""):
            m=re.search(rf"([\d.,]+)\s*{unit}\s*{label}\b", facts_text, re.I)
            return number(m[1]) if m else None
        price_meta=s.select_one('meta[itemprop="price"][content]')
        price = number(price_meta["content"]) if price_meta else (number(m[1]) if (m:=re.search(r"€\s*([\d.,]+)\s*Kaufpreis",facts_text)) else None)
        living = before("Wohnfläche","m²")
        rooms = before("Zimmer")
    else:
        price = label_number(text,"Kaufpreis","€")
        living = label_number(text,r"Wohnfläche(?:\s+ca\.)?","m²")
        rooms = label_number(text,"Zimmer")
    plot=label_number(text,"(?:Grundstücksfläche|Grundfläche)","m²")
    hwb=label_number(text,"(?:HWB(?:[- ]Wert)?|Heizwärmebedarf)",r"(?:kWh|kWh/m²)")
    fgee=label_number(text,"fGEE(?:[- ]Wert)?")
    rawslug=unquote(urlsplit(url).path)
    loc=(postcode+" "+(rawslug.split("/")[5].replace("-"," ") if source==RAI and len(rawslug.split("/"))>5 else ""))
    km_loc=re.search(r"\b"+postcode+r"\s+([A-Za-zÄÖÜäöüß .-]{2,45})", text)
    if source==KM:
        marker=s.select_one("ion-icon[name=location-outline]")
        address=marker.find_next_sibling("b").get_text(" ",strip=True) if marker and marker.find_next_sibling("b") else ""
        loc=re.sub(r"\s+"," ",address).strip() if postcode in address else postcode
    description = s.select_one('meta[property="og:description"]')
    desc=description.get("content") if description else None
    # Keep marked property content; avoid account/site boilerplate.
    if source==KM:
        props=s.select_one("[itemprop=description]")
        if props:desc=props.get_text(" ",strip=True)
    if not desc:
        desc=title
    p=ParsedListing(source,canonical(url),object_id,title,desc,int(price) if price else None,living,plot,rooms,loc.strip(),"municipality_only")
    p.energy_hwb=hwb
    p.energy_fgee=fgee
    p.year_built=int(v) if (v:=label_number(text,"Baujahr")) and 1700<=v<=2100 else None
    p.heating=(m[0] if (m:=re.search(r"\b(?:Ölzentralheizung|Ölheizung|Gaszentralheizung|Gasheizung|Pelletsheizung|Wärmepumpe|Fernwärme|Holzheizung)\b",text,re.I)) else None)
    all_images=[]
    for im in s.select("img[src], img[data-src], meta[property='og:image']"):
        raw=im.get("data-src") or im.get("src") or im.get("content") or ""
        absolute=urljoin(url,raw)
        # Provider gallery endpoints, not logos, account portraits or generic page banners.
        if source==KM and re.search(r"/api/images/picture/\d+/(?:thumb|large)", absolute):
            all_images.append(re.sub(r"/thumb(?=[?/]|$)","/large",absolute))
        elif source==RAI and re.search(r"/realty-media/\d+/",absolute) and not re.search(r"logo|portrait|avatar",absolute,re.I):
            all_images.append(absolute)
    p.image_urls=list(dict.fromkeys(all_images))
    if source==RAI:
        p.pdf_urls=list(dict.fromkeys(urljoin(url,a["href"]) for a in s.select("a[href]") if re.search(r"/realty-media/\d+/[^?]*\.pdf(?:\?|$)",a["href"],re.I)))
    for field in ("price_eur","living_area_m2","plot_area_m2","rooms","energy_hwb","energy_fgee","year_built","heating"):
        val=getattr(p,field)
        if val is not None:add_evidence(p,field,val,"Regionalportal · sichtbares Feld",str(val),"derived")
    if re.search(r"\b(?:Geschäftslokal|Geschäftshaus|Anlageobjekt|Wohn- und Geschäftshaus|Mehrfamilienhaus)\b",title+" "+str(desc),re.I):
        p.warnings.append("Mischnutzung oder mehrere Wohneinheiten: Wohnfläche manuell prüfen.")
    if not (p.price_eur and p.living_area_m2):
        p.warnings.append("Preis/Wohnfläche nicht sicher ausgelesen; manuell prüfen.")
    return p

def register_regional_portals():
    import app.main as main
    import app.immoscout_support as support
    import app.immoscout_dynamic_search as dynamic
    import app.search_automation as automation
    import app.search_performance as performance
    import app.candidate_preimport_dedupe as dedupe
    from app.storage import get_search_profile, upsert_search_candidate, update_search_profile_run, list_search_candidates, source_url_exists
    old_provider=support.provider_for_url
    old_id=support.external_id_for_url
    old_canonical=support.canonical_listing_url
    old_parse=support.parse_listing_multi
    old_cached=main.parse_listing
    old_validate=dynamic.validate_search_profile_url_dynamic
    old_resolve=main.resolve_search_urls
    import app.new_listing_email as email
    old_run=email._RUN_SEARCH or main.run_search_profile
    support.provider_for_url=lambda url:provider(url) or old_provider(url)
    support.external_id_for_url=lambda url:identity(url)[2] if identity(url) else old_id(url)
    support.canonical_listing_url=lambda url:canonical(url) if provider(url) else old_canonical(url)
    support.parse_listing_multi=lambda url,html:parse(url,html) if provider(url) else old_parse(url,html)
    main.parse_listing=lambda url,html:parse(url,html) if provider(url) else old_cached(url,html)
    old_key=main.listing_key
    main.listing_key=lambda url:":".join((identity(url)[0],identity(url)[2])) if identity(url) else old_key(url)

    def validate(source,url,data,areas):
        if source not in NAMES:return old_validate(source,url,data,areas)
        if not re.findall(r"\b\d{4}\b",str(areas or "")):
            raise HTTPException(400,"Für regionale Portale mindestens eine PLZ wählen.")
        custom=str(url or "").strip()
        if custom and (len(custom.splitlines())!=1 or provider(custom)!=source):
            raise HTTPException(400,"Eigene Such-URL muss vom ausgewählten Portal stammen.")
        data["search_url_mode"]="custom" if custom else "automatic"
        return source,custom or DEFAULT_URLS[source]

    dynamic.validate_search_profile_url_dynamic=validate
    support._validate_search_profile_url=validate
    old_auto=dynamic._is_auto_url
    dynamic._is_auto_url=lambda source,url:url==DEFAULT_URLS[source] if source in NAMES else old_auto(source,url)
    main.resolve_search_urls=lambda profile:[str(profile.get("search_url") or DEFAULT_URLS[profile["source_name"]])] if profile.get("source_name") in NAMES else old_resolve(profile)
    main.resolve_search_url=lambda profile:"\n".join(main.resolve_search_urls(profile))

    async def run(profile_id,max_results=80):
        profile=get_search_profile(profile_id)
        source=(profile or {}).get("source_name")
        if source not in NAMES:return await old_run(profile_id,max_results)
        areas=set(re.findall(r"\b\d{4}\b",str(profile.get("area_ids") or "")))
        if not areas:raise ValueError("Keine PLZ ausgewählt")
        base=main.resolve_search_urls(profile)[0]
        found={}
        signature=set()
        page=base
        # Public listing pages only. Limit load and never infer offline from incomplete results.
        for i in range(1,21):
            html=await main.fetch_html(page)
            candidates, all_count=links(html,page,areas)
            if not all_count:
                if i==1 and not re.search(r"Keine Immobilien|Keine Ergebnisse|Keine Treffer|0 Immobilien|Aktuell sind zu dieser Kategorie keine passenden Immobilien",BeautifulSoup(html,"html.parser").get_text(" ",strip=True),re.I):
                    raise RuntimeError(f"{NAMES[source]}: Suchseite ohne erkannte Angebote")
                if source==brokers.SREAL and base==brokers.URLS[brokers.SREAL] and urlsplit(page).path==urlsplit(base).path:
                    page=brokers.SREAL_LB
                    continue
                break
            soup=BeautifulSoup(html,"html.parser")
            sig=tuple(sorted(a["href"] for a in soup.select("a[href]") if identity(urljoin(page,a["href"]))))
            if not sig or sig in signature:break
            signature.add(sig)
            for url in candidates:
                found.setdefault(identity(url)[2],url)
            if len(found)>=max_results:break
            if source==brokers.KOEPPL:
                nxt=next((urljoin(page,a["href"]) for a in soup.select("a[href]") if provider(urljoin(page,a["href"]))==source and dict(parse_qsl(urlsplit(urljoin(page,a["href"])).query)).get("page_of_id_24")==str(i+1)),None)
                if not nxt:break
                page=nxt
            elif source==brokers.SREAL:
                current_no=int(dict(parse_qsl(urlsplit(page).query)).get("p") or 1)
                nxt=next((urljoin(page,a["href"]) for a in soup.select("a[href]") if provider(urljoin(page,a["href"]))==source and urlsplit(urljoin(page,a["href"])).path==urlsplit(page).path and dict(parse_qsl(urlsplit(urljoin(page,a["href"])).query)).get("p")==str(current_no+1)),None)
                if nxt:page=nxt
                elif base==brokers.URLS[brokers.SREAL] and urlsplit(page).path==urlsplit(base).path:page=brokers.SREAL_LB
                else:break
            elif source in {brokers.SCHILCHER,brokers.RESCH,brokers.SCHMUCK}:break
            elif source==KM:
                nxt=soup.select_one("#pagination .page-next:not(.disabled)[data-offset]")
                if not nxt:break
                query=dict(parse_qsl(urlsplit(base).query))
                query.update({"realty_type":"Haus (Kauf)","offset":nxt["data-offset"],"view_mode":"list"})
                page="https://www.keinmakler.com/provisionsfreie-privatimmobilien?"+urlencode(query)
            else:
                nxt=next((urljoin(page,a["href"]) for a in soup.select("a[href]") if provider(urljoin(page,a["href"]))==source and dict(parse_qsl(urlsplit(urljoin(page,a["href"])).query)).get("page")==str(i+1) and not identity(urljoin(page,a["href"]))),None)
                if not nxt:break
                page=nxt
        matched=0
        detail_errors=0
        for url in list(found.values())[:max_results]:
            try:
                raw=await main.fetch_html(url)
                p=parse(url,raw)
                if source in brokers.NAMES and not any(str(p.location_text or "").startswith(code+" ") for code in areas):
                    continue
                matched+=1
                status,reasons=main.evaluate_candidate(profile,p)
                existing=support.find_existing_house_for_source(url,p)
                if existing:status="imported"
                elif p.warnings:
                    if status=="new":status="review"
                    reasons+=p.warnings
                candidate=upsert_search_candidate(profile_id,url,p.title,status=status,imported_house_id=str(existing["id"]) if existing else None,facts=main.facts_from_parsed(p),filter_reasons=reasons)
                # Same-source and high-confidence cross-portal matching also happens at import.
                if not existing and status in {"new","review"}:
                    existing,method,score,details=await support.find_probable_duplicate(p)
                    if existing and method:
                        cand=next((c for c in list_search_candidates(profile_id) if c.get("source_url")==url),None)
                        if cand:await dedupe._merge_into_existing_house(profile_id,cand,p,raw,existing,method,score,details)
            except Exception as exc:
                detail_errors+=1
                existing=support.find_existing_house_for_source(url)
                if not existing and source not in {brokers.SREAL,brokers.RESCH,brokers.SCHMUCK}:
                    upsert_search_candidate(profile_id,url,"Regionalportal · Detailprüfung offen",status="review",filter_reasons=[str(exc)[:180]])
        if source in brokers.NAMES and found and detail_errors>=min(len(found),max_results):
            raise RuntimeError(f"{NAMES[source]}: keine erreichbaren/verwertbaren Objektdetails")
        update_search_profile_run(profile_id,matched if source in brokers.NAMES else len(found))
        return matched if source in brokers.NAMES else len(found)
    email._RUN_SEARCH=run
    main.run_search_profile=email.run_search_with_new_listing_email
    automation.run_search_profile=email.run_search_with_new_listing_email
