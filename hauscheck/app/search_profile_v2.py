"""Accessible local map and synchronized controls for existing search profiles."""
from __future__ import annotations

import html
import json
import re

from app.regional_portals import NAMES

# BEV geographic locality centroids, rounded; the PLZ include neighboring localities.
# Pins are selection anchors, not purported legal postcode boundaries.
AREAS = [
    ("8541", "Bad Schwanberg", 46.7522, 15.1945),
    ("8542", "St. Peter im Sulmtal", 46.7574, 15.2498),
    ("8543", "St. Martin im Sulmtal", 46.7592, 15.2922),
    ("8551", "Wies", 46.7189, 15.2617),
    ("8544", "Pölfing-Brunn", 46.7253, 15.2904),
    ("8552", "Eibiswald", 46.6827, 15.2421),
    ("8553", "St. Oswald / Soboth", 46.7028, 15.1545),
    ("8455", "Oberhaag", 46.6839, 15.3367),
    ("8453", "St. Johann im Saggautal", 46.7024, 15.4009),
    ("8454", "Arnfels", 46.6751, 15.4004),
    ("8443", "Gleinstätten", 46.7512, 15.3725),
    ("8523", "Frauental", 46.8130, 15.2456),
]
MAP = r"""
<section class="hc-area"><div class="hc-section-heading"><div><h2>Suchgebiet auf der Karte</h2><p class="muted">Ort antippen oder per Tastatur auswählen. Pins zeigen Ortslagen, nicht exakte PLZ-Grenzen.</p></div><span class="pill" data-area-count></span></div>
<div class="hc-search-map" aria-label="Karte der Suchgebiete" data-search-map></div>
<div class="hc-area-grid" data-area-buttons></div><small class="muted">Weitere Postleitzahlen im Feld unten ergänzen. Einträge außerhalb der Karte bleiben erhalten.</small></section>
"""
STYLE = """
<style>
.hc-area{margin:16px 0 20px; padding:16px;border:1px solid var(--border,#344758);border-radius:16px;background:#0d141b}
.hc-section-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.hc-section-heading h2{margin:0;font-size:19px}.hc-section-heading p{margin:5px 0 10px}
.hc-search-map{height:320px;border-radius:12px;overflow:hidden;background:#1a2934;margin:8px 0 14px;isolation:isolate}
.hc-area-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:7px;margin:10px 0}
.hc-area-grid button{background:#1d2935;border:1px solid #344758;color:inherit;text-align:left;justify-content:flex-start;font-size:13px;width:100%;padding:8px;min-height:44px}
.hc-area-grid button[aria-pressed=true]{background:#174633;border-color:#42b883;color:#dcffea}
.hc-map-marker{border-radius:10px;background:#192934;border:1px solid #718a9f;color:white;font:700 12px sans-serif;text-align:center;padding:5px 6px;white-space:nowrap;box-shadow:0 2px 6px #0008}
.hc-map-marker.hc-selected{background:#11613e;border-color:#a4f5c5}
.hc-map-marker:focus-visible,.hc-area-grid button:focus-visible{outline:3px solid #facc15;outline-offset:2px}
.hc-range-wrap{display:flex;align-items:center;gap:8px}.hc-range-wrap input[type=range]{width:100%;min-width:0;margin:6px 0 14px;padding:0;accent-color:#4da3ff}.hc-range-wrap input[type=number]{width:116px;min-width:85px}
.hc-form-section{padding:10px 0 0;margin-top:16px;border-top:1px solid #263746}
.hc-switch{display:flex;align-items:center;gap:8px;min-height:44px}.hc-switch input{width:24px;height:24px;accent-color:#42b883}
.hc-form-section h2{font-size:20px;margin:0 0 5px}
@media(max-width:600px){.hc-search-map{height:300px}.hc-area{padding:12px}.hc-area-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
"""
SCRIPT = r"""
<script>
(() => {
 const form=document.querySelector('form[data-dynamic-portal-search]');
 if(!form)return;
 const codes=form.querySelector('[name=area_ids]'),region=form.querySelector('[name=regions]');
 const areas=__AREAS__; const names=new Map(areas.map(a=>[a[0],a[1]]));
 const grid=form.querySelector('[data-area-buttons]'),count=form.querySelector('[data-area-count]');
 const selected=()=>new Set((codes.value.match(/\b\d{4}\b/g)||[]));
 const buttons=new Map(),markers=new Map();
 function draw(){
  const set=selected(); count.textContent=set.size+' aktiv';
  for(const [code,btn] of buttons){const on=set.has(code);btn.setAttribute('aria-pressed',String(on));btn.textContent=(on?'✓ ':'＋ ')+code+' · '+names.get(code);}
  for(const [code,marker] of markers){const el=marker.getElement();if(el){el.classList.toggle('hc-selected',set.has(code));el.setAttribute('aria-pressed',String(set.has(code)));}}
 }
 function toggle(code){
  const set=selected();if(set.has(code))set.delete(code);else set.add(code);
  codes.value=[...set].join(',');
  // Labels are descriptive, PLZ are authoritative. Preserve arbitrary user-supplied labels.
  codes.dispatchEvent(new Event('input',{bubbles:true})); draw();
 }
 for(const [code,name] of areas){const b=document.createElement('button');b.type='button';b.addEventListener('click',()=>toggle(code));grid.append(b);buttons.set(code,b);}
 codes.addEventListener('input',draw);
 form.addEventListener('submit',e=>{if(!selected().size&&['keinmakler.com','raiffeisen-immobilien.at','koeppl.immo','schilcherland-real.com','sreal.at','immoresch.at','schmuck-immobilien.at'].includes(form.querySelector('[name=source_name]').value)){codes.setCustomValidity('Mindestens eine PLZ wählen.');codes.reportValidity();e.preventDefault();e.stopImmediatePropagation();}});
 codes.addEventListener('input',()=>codes.setCustomValidity(''));
 if(window.L){
  const map=L.map(form.querySelector('[data-search-map]'),{scrollWheelZoom:false}).setView([46.731,15.28],11);
  L.tileLayer('https://mapsneu.wien.gv.at/basemap/geolandbasemap/normal/google3857/{z}/{y}/{x}.png',{maxZoom:19,attribution:'© basemap.at · CC BY 4.0'}).addTo(map);
  for(const [code,name,lat,lng] of areas){
   const icon=L.divIcon({className:'hc-map-marker',html:code,iconSize:[48,25],iconAnchor:[24,12]});
   const marker=L.marker([lat,lng],{icon,keyboard:true,title:code+' '+name,alt:code+' '+name}).addTo(map);
   marker.bindTooltip(name);marker.on('click',()=>toggle(code));
   const el=marker.getElement();if(el){el.setAttribute('role','button');el.setAttribute('aria-label',code+' '+name);el.addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();toggle(code);}});}
   markers.set(code,marker);
  }
  map.fitBounds(areas.map(a=>[a[2],a[3]]),{padding:[25,25]});
 }else{form.querySelector('[data-search-map]').hidden=true;}
 draw();
 // Sliders mirror exact existing values but never clamp/round them on load or submit.
 const controls={soft_max_price_eur:[0,600000,5000],max_price_eur:[0,900000,5000],min_living_area_m2:[0,350,5],min_plot_area_m2:[0,5000,50],hwb_warn:[0,500,5],hwb_reject:[0,500,5],run_interval_minutes:[15,1440,15],max_results:[10,160,1],auto_import_min_score:[0,100,1],auto_import_limit_per_run:[1,10,1]};
 for(const [name,[min,max,step]] of Object.entries(controls)){
  const input=form.querySelector('[name='+name+']');if(!input)continue;
  const wrap=document.createElement('div');wrap.className='hc-range-wrap';input.before(wrap);wrap.append(input);
  const r=document.createElement('input');r.type='range';r.min=min;r.max=max;r.step=step;r.setAttribute('aria-label',input.previousElementSibling?.textContent||name);wrap.prepend(r);
  const sync=()=>{const v=Number(input.value);r.value=String(Math.max(min,Math.min(max,v)));r.disabled=input.value===''||v<min||v>max;};
  r.addEventListener('input',()=>{input.value=r.value;input.dispatchEvent(new Event('input',{bubbles:true}));});
  input.addEventListener('input',sync);sync();
 }
 const enabled=form.querySelector('[name=enabled]');
 if(enabled){const wrap=document.createElement('label');wrap.className='hc-switch';const cb=document.createElement('input');cb.type='checkbox';cb.checked=enabled.value==='1';cb.setAttribute('role','switch');const title=document.createElement('span');title.textContent=cb.checked?'Suche aktiv':'Suche pausiert';cb.addEventListener('change',()=>{enabled.value=cb.checked?'1':'0';title.textContent=cb.checked?'Suche aktiv':'Suche pausiert';enabled.dispatchEvent(new Event('change',{bubbles:true}));});wrap.append(cb,title);enabled.before(wrap);enabled.hidden=true;}
 const source=form.querySelector('[name=source_name]'),preview=form.querySelector('[data-url-preview]');
 function regionalPreview(){if(['keinmakler.com','raiffeisen-immobilien.at','koeppl.immo','schilcherland-real.com','sreal.at','immoresch.at','schmuck-immobilien.at'].includes(source.value)){preview.textContent=form.querySelector('[name=search_url]').value.trim()?'Eigene Such-URL · PLZ werden lokal geprüft.':'Automatisch · regionale Kaufangebote · PLZ werden lokal geprüft.';}}
 form.addEventListener('input',regionalPreview);form.addEventListener('change',regionalPreview);regionalPreview();
})();
</script>
"""

def register_search_profile_v2(app):
    import app.modern_ui as modern
    import app.immoscout_dynamic_search as dynamic
    import app.search_lifecycle_ui as lifecycle
    old=modern._profile_form
    def form(profile=None,action=""):
        src=str((profile or {}).get("source_name") or "willhaben.at")
        content=old(profile,action)
        options="".join(f'<option value="{source}" {"selected" if src==source else ""}>{html.escape(label)}</option>' for source,label in NAMES.items())
        content=content.replace("</select>",options+"</select>",1)
        if src in NAMES:
            content=re.sub(r'(<option value="(?:willhaben.at|immobilienscout24.at|peisser.at)")\s+selected',r'\1',content)
        # Keep previous raw form field values, even zero/blank.
        if profile:
            for field in ("regions","area_ids","soft_max_price_eur","max_price_eur","min_living_area_m2","min_plot_area_m2","hwb_warn","hwb_reject","exclude_roads","auto_import_min_score","run_interval_minutes","max_results","auto_import_limit_per_run"):
                if field in profile:
                    value=html.escape(str(profile[field]) if profile[field] is not None else "",quote=True)
                    content=re.sub(r'(<input\b[^>]*\bname="'+field+r'"[^>]*\bvalue=")[^"]*(")',lambda m:m[1]+value+m[2],content,count=1)
        else:
            content=re.sub(r'(<input\b[^>]*name="regions"[^>]*value=")[^"]*(")',r'\1Wies, Eibiswald, Pölfing-Brunn\2',content,count=1)
        content=content.replace('<label>PLZ / Suchgebiete</label>',MAP+'<label>PLZ / Suchgebiete</label>',1)
        content=content.replace('<label>Regionen / Orte</label>', '<label>Regionen / Orte (Beschreibung)</label>')
        content=content.replace("Willhaben und ImmobilienScout werden per PLZ gesucht. Bei Peisser prüft HausCheck automatisch Seiten 1 bis 10 und filtert PLZ, Preis und Fläche lokal.", "Willhaben und ImmobilienScout suchen je PLZ. Peisser, Keinmakler, Raiffeisen, Köppl, Schilcherland Real, s REAL, Resch und Schmuck werden über öffentliche Suchseiten abgefragt und lokal nach PLZ, Preis und Fläche geprüft.")
        content=content.replace('<div class="grid" style="margin-top:12px">','<div class="hc-form-section"><h2>Preis, Fläche und Energie</h2><p class="muted">Grenzwerte per Regler oder exakt im Zahlenfeld.</p></div><div class="grid" style="margin-top:12px">',1)
        content=content.replace('<label>Ausschluss-/Prüfbegriffe</label>','<div class="hc-form-section"><h2>Ausschluss und Automatik</h2></div><label>Ausschluss-/Prüfbegriffe</label>',1)

        path="../../map-assets" if action else "../../../map-assets"
        return STYLE+f'<link rel="stylesheet" href="{path}/vendor/leaflet.css"><script src="{path}/vendor/leaflet.js"></script>'+content+SCRIPT.replace("__AREAS__",json.dumps(AREAS,ensure_ascii=True))
    modern._profile_form=form
    dynamic._profile_form=form
    lifecycle._new_profile_form=lambda:form(None,"profiles")
    import app.immoscout_support as support
    support._profile_form_html=lifecycle._new_profile_form

    from fastapi.responses import HTMLResponse
    from app.storage import list_search_profiles, connect
    lifecycle._remove_route(app, "/settings/search", "GET")
    @app.get("/settings/search", response_class=HTMLResponse)
    def search_profile_overview():
        profiles=list_search_profiles()
        names={**NAMES,"willhaben.at":"Willhaben","immobilienscout24.at":"ImmobilienScout24","peisser-immobilien.at":"Peisser Immobilien"}
        cards=[]
        for profile in profiles:
            pid=html.escape(str(profile["id"]),quote=True)
            codes=re.findall(r"\b\d{4}\b",str(profile.get("area_ids") or ""))
            count=len(codes)
            with connect() as con:
                candidates=con.execute("SELECT COUNT(*) FROM search_candidates WHERE profile_id=?",(profile["id"],)).fetchone()[0]
            enabled=bool(profile.get("enabled"))
            pills="".join(f'<span class="pill">{html.escape(code)}</span>' for code in codes)
            title=html.escape(str(profile.get("name") or "Suchprofil"))
            portal=html.escape(names.get(profile.get("source_name"),str(profile.get("source_name"))))
            mode={"manual":"manuell","review":"Import nach Prüfung","automatic":"Auto-Import"}.get(profile.get("automation_mode"),"manuell")
            last=html.escape(str(profile.get("last_run_status") or "Noch kein Suchlauf"))
            max_price=profile.get("max_price_eur")
            price=(f'{float(max_price):,.0f} €'.replace(',','.') if max_price else "offen")
            cards.append(f"""<div class="card"><div class="hc-section-heading"><div><h2>{title}</h2><p class="muted">{portal}</p></div><span class="pill {'good' if enabled else 'bad'}">{'aktiv' if enabled else 'pausiert'}</span></div>
              <p>{count} PLZ · bis {price} · {mode}</p><p>{pills}</p><p class="muted">{candidates} Kandidaten · {last}</p>
              <div class="action-row"><a class="button" href="search/{pid}/edit">Karte &amp; Filter bearbeiten</a><form method="post" action="search/profiles/{pid}/delete" data-no-loading="true" onsubmit="return confirm('Suchprofil inklusive Kandidaten und Preisverlauf löschen? Hausakten bleiben erhalten.')"><button class="danger" type="submit">Löschen</button></form></div></div>""")
        body=STYLE+'<div class="page-heading"><div><h1>Suchprofile</h1><p>Suchgebiet auf der Karte wählen und Filter je Portal einstellen.</p></div><a class="button" href="search/new">＋ Neues Profil</a></div><div class="grid">'+(''.join(cards) or '<div class="card">Noch kein Profil</div>')+'</div>'
        return modern.modern_layout("Suchprofile",body,home_href="../../")
