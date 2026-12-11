from __future__ import annotations
import base64
import hmac
import io
import json
import math
import re
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Depends, Query
from fastapi.responses import HTMLResponse
from PIL import Image, ImageDraw

APP = FastAPI(title="HausCheck Geo Browser")
Image.MAX_IMAGE_PIXELS = 20_000_000
CHUNK = 12_000
LIMIT = 8_000_000
CACHE: OrderedDict = OrderedDict()
LOCK = Lock()
TOKEN = ""
TILES = "https://mapsneu.wien.gv.at/basemap"
KV = "https://api.kartaview.org/2.0/photo/"
HEADERS = {"User-Agent": "HausCheck-Geo-Browser/0.1 (personal property research)", "Accept": "*/*"}

def auth(request: Request):
    token = TOKEN
    supplied = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(supplied, "Bearer " + token):
        raise HTTPException(401, "API token required")

def bounded_get(url, params=None, limit=LIMIT):
    # Fixed, public provider endpoints only. No redirects, no arbitrary URLs.
    try:
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=False, headers=HEADERS) as client:
            with client.stream("GET", url, params=params) as response:
                response.raise_for_status()
                chunks = bytearray()
                for part in response.iter_bytes():
                    chunks.extend(part)
                    if len(chunks) > limit:
                        raise ValueError("provider response exceeds limit")
                return bytes(chunks)
    except (httpx.HTTPError, ValueError) as e:
        raise HTTPException(502, "Provider request failed: " + type(e).__name__)

def check_coords(lat, lng):
    if not (math.isfinite(lat) and math.isfinite(lng) and 46.3 <= lat <= 49.1 and 9.4 <= lng <= 17.2):
        raise HTTPException(422, "Coordinates must be within Austria's bounding region")

def links(lat, lng, heading=0):
    check_coords(lat, lng)
    center = f"{lat:.7f},{lng:.7f}"
    return {
        "google_maps": "https://www.google.com/maps/@" + "?" + urlencode({"api":1, "map_action":"map", "center":center, "zoom":19, "basemap":"satellite"}),
        "google_streetview": "https://www.google.com/maps/@" + "?" + urlencode({"api":1, "map_action":"pano", "viewpoint":center, "heading":heading}),
        "google_note": "Official browser links and on-demand viewport. No batch download or scheduled Google analysis.",
        "open_aerial": "https://basemap.at/orthofoto/",
        "kartaview": "https://kartaview.org/map/"
    }

def world_pixel(lat, lng, z):
    n = 256 * (2**z)
    return ((lng+180)/360*n, (1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2*n)

def remember(image, metadata):
    b = io.BytesIO()
    image.convert("RGB").save(b, "JPEG", quality=89, optimize=True)
    raw = b.getvalue()
    if len(raw) > LIMIT:
        raise HTTPException(502, "Image too large")
    key = secrets.token_hex(16)
    now = time.monotonic()
    with LOCK:
        for k in list(CACHE):
            if CACHE[k][0] < now:
                del CACHE[k]
        CACHE[key] = (now+600, raw)
        while len(CACHE)>12:
            CACHE.popitem(last=False)
    return dict(metadata, image_id=key, width=image.width, height=image.height, total_bytes=len(raw), chunk_bytes=CHUNK, expires_seconds=600, mime_type="image/jpeg")

def read_image(raw):
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            return im.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(502, "Provider returned no valid image")

@APP.get("/api/health", dependencies=[Depends(auth)])
def health():
    return {"ok":True,"version":"0.2.7","google_mode":"on_demand_browser","providers":["basemap.at","KartaView","BEV Kataster"],"chunk_bytes":CHUNK}

@APP.get("/api/links", dependencies=[Depends(auth)])
def get_links(lat:float, lng:float, heading:int=Query(0, ge=0, le=359)):
    return links(lat,lng,heading)

@APP.get("/api/browser/view", dependencies=[Depends(auth)])
def browser_view(lat:float,lng:float,heading:int=Query(0,ge=0,le=359),pitch:int=Query(0,ge=-60,le=60),fov:int=Query(80,ge=20,le=110),mode:str=Query("street",pattern="^(street|satellite|coverage)$"),select_x:int|None=Query(None,ge=0,lt=1100),select_y:int|None=Query(None,ge=0,lt=740),render_wait:int=Query(8,ge=0,le=12),headed:bool=False,pano:str|None=Query(None,pattern="^[A-Za-z0-9_-]{1,200}$")):
    check_coords(lat,lng)
    from maps_browser import capture
    if (select_x is None)!=(select_y is None) or (select_x is not None and mode!="coverage"):
        raise HTTPException(422,"Both selection coordinates require coverage mode")
    if pano is not None and mode!="street":
        raise HTTPException(422,"Panorama ID requires street mode")
    raw,meta=capture(lat,lng,heading,pitch,fov,mode,select_x,select_y,render_wait,headed,pano)
    return remember(read_image(raw),meta)

BEV_POINT = "https://kataster.bev.gv.at/api/getLocationInformation"
BEV_WMS = "https://data.bev.gv.at/geoserver/BEVdataKAT/wms"

def cadastre_json(url, params):
    try:
        data=json.loads(bounded_get(url,params,limit=800000))
        if not isinstance(data,(dict,list)):
            raise ValueError("Invalid response")
        # Never request ownership data. Avoid returning any unexpected personal fields.
        def clean(v):
            if isinstance(v,dict):
                return {k:clean(x) for k,x in v.items() if not re.search(r"eigent[uü]|owner|person|geburtsdatum",k,re.I)}
            if isinstance(v,list):
                return [clean(x) for x in v]
            return v
        data=clean(data)
        if len(json.dumps(data,ensure_ascii=False).encode())>30000:
            raise HTTPException(502,"Cadastre response too large")
        return data
    except (ValueError,TypeError):
        raise HTTPException(502,"BEV returned no valid JSON")

@APP.get("/api/cadastre/point",dependencies=[Depends(auth)])
def cadastre_point(lat:float,lng:float):
    check_coords(lat,lng)
    params={"center":f"{lng:.8f},{lat:.8f}"}
    return {"provider":"BEV Katasterservice","source":BEV_POINT+"?"+urlencode(params),"lat":lat,"lng":lng,"data":cadastre_json(BEV_POINT,params),"note":"Public cadastral point data; verify parcel identifiers and official areas. No ownership query."}

@APP.get("/api/cadastre/parcel",dependencies=[Depends(auth)])
def cadastre_parcel(kg:str=Query(...,pattern=r"^\d{5}$"),gnr:str=Query(...,pattern=r"^\.?\d{1,8}(/\d{1,8})?$")):
    url=f"https://kataster.bev.gv.at/api/gst/{kg}/{gnr}/"
    data=cadastre_json(url,None)
    props=data.get("properties") if isinstance(data,dict) else None
    if not isinstance(props,dict):
        raise HTTPException(502,"Unexpected BEV parcel data")
    uses=props.get("nutzungen",[])
    areas=[u.get("fl") for u in uses if isinstance(u,dict)] if isinstance(uses,list) else []
    total=sum(areas) if areas and len(areas)==len(uses) and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>=0 for v in areas) else None
    return {"provider":"BEV Katasterservice","source":url,"kg":kg,"gnr":gnr,"area_from_uses_m2":total,"data":data,"note":"Sum of reported cadastral use areas. Verify against explicit parcel area; sale may include multiple parcels."}

PARCEL_CACHE: OrderedDict = OrderedDict()
PARCEL_CACHE_LOCK = Lock()

def area_samples(radius_m, step_m):
    # Deterministic circular sampling grid; not a complete parcel inventory.
    n=math.ceil(radius_m/step_m)
    return sorted(((x*step_m,y*step_m) for x in range(-n,n+1)
        for y in range(-n,n+1) if math.hypot(x*step_m,y*step_m)<=radius_m),
        key=lambda p:(math.hypot(*p),p[0],p[1]))

def parcel_summary(kg,gnr):
    key=(kg,gnr)
    now=time.monotonic()
    with PARCEL_CACHE_LOCK:
        cached=PARCEL_CACHE.get(key)
        if cached and cached[0]>now:
            PARCEL_CACHE.move_to_end(key)
            return cached[1],True
    r=cadastre_parcel(kg,gnr)
    uses=r["data"]["properties"].get("nutzungen",[])
    building=sum(u["fl"] for u in uses if isinstance(u,dict)
        and str(u.get("ns"))=="41" and isinstance(u.get("fl"),(int,float))
        and math.isfinite(u["fl"]) and u["fl"]>=0)
    summary={"kg":kg,"gnr":gnr,"area_m2":r["area_from_uses_m2"],
        "building_area_m2":building,"source":r["source"]}
    with PARCEL_CACHE_LOCK:
        PARCEL_CACHE[key]=(now+900,summary)
        PARCEL_CACHE.move_to_end(key)
        while len(PARCEL_CACHE)>512:
            PARCEL_CACHE.popitem(last=False)
    return summary,False

@APP.get("/api/cadastre/search-area",dependencies=[Depends(auth)])
def cadastre_search_area(lat:float,lng:float,area_m2:int=Query(...,ge=20,le=1000000),
    radius_m:int=Query(120,ge=25,le=250),step_m:int=Query(30,ge=15,le=75),
    tolerance_pct:float=Query(10,ge=0,le=50),offset:int=Query(0,ge=0),
    limit:int=Query(8,ge=1,le=12),buildings_only:bool=True):
    check_coords(lat,lng)
    samples=area_samples(radius_m,step_m)
    page=samples[offset:offset+limit]
    found={}
    errors=[]
    empty=0
    cache_hits=0
    processed=0
    started=time.monotonic()
    for east,north in page:
        if processed and time.monotonic()-started>15:
            break
        processed+=1
        a=lat+north/111195
        b=lng+east/(111195*math.cos(math.radians(lat)))
        try:
            r=cadastre_point(a,b)
            features=r["data"].get("features",[])
            p=features[0]["properties"].get("gst") if features else None
            if not isinstance(p,dict) or not p.get("gnr"):
                empty+=1
                continue
            kg=str(p.get("kgez",""))
            gnr=str(p["gnr"])
            if not re.fullmatch(r"\d{5}",kg) or not re.fullmatch(r"\.?\d{1,8}(/\d{1,8})?",gnr):
                raise ValueError("Invalid parcel identifier")
            key=(kg,gnr)
            if key in found:
                continue
            summary,hit=parcel_summary(kg,gnr)
            cache_hits+=int(hit)
            if summary["area_m2"] is None:
                raise ValueError("Parcel area unavailable")
            delta=summary["area_m2"]-area_m2
            found[key]=dict(summary,sample_lat=a,sample_lng=b,
                distance_m=round(math.hypot(east,north),1),difference_m2=delta,
                difference_pct=round(100*delta/area_m2,2),exact_match=delta==0,
                within_tolerance=abs(delta)<=area_m2*tolerance_pct/100)
        except (HTTPException,ValueError,TypeError,KeyError,AttributeError) as e:
            errors.append({"sample_lat":a,"sample_lng":b,"reason":str(e.detail)[:120] if isinstance(e,HTTPException) else type(e).__name__})
    ranked=sorted((r for r in found.values() if not buildings_only or r["building_area_m2"]>0),
        key=lambda r:(abs(r["difference_m2"]),r["distance_m"],r["gnr"]))
    next_offset=offset+processed
    return {"provider":"BEV Katasterservice","target_area_m2":area_m2,"radius_m":radius_m,
        "step_m":step_m,"tolerance_pct":tolerance_pct,"total_sample_points":len(samples),
        "processed_sample_points":processed,"next_offset":next_offset if next_offset<len(samples) else None,
        "unique_parcels_on_page":len(found),"cache_hits":cache_hits,"empty_points":empty,
        "candidates":ranked,"errors":errors,"buildings_only":buildings_only,
        "note":"Sampled points, not exhaustive. Merge pages by kg/gnr and rank by absolute area difference. Sample coordinates are not addresses. Area is sum of cadastral uses; listing may include multiple parcels."}

@APP.get("/api/cadastre/wms",dependencies=[Depends(auth)])
def cadastre_wms(lat:float,lng:float):
    check_coords(lat,lng)
    params={"service":"WMS","request":"GetFeatureInfo","version":"1.1.1","layers":"DKM_GST","query_layers":"DKM_GST","styles":"","bbox":f"{lng-.0002:.8f},{lat-.0002:.8f},{lng+.0002:.8f},{lat+.0002:.8f}","srs":"EPSG:4326","width":101,"height":101,"x":50,"y":50,"info_format":"application/json","format":"image/png","feature_count":5}
    return {"provider":"BEV DKM WMS","source":BEV_WMS+"?"+urlencode(params),"lat":lat,"lng":lng,"data":cadastre_json(BEV_WMS,params),"note":"Cadastral map snapshot; not necessarily current or authoritative area."}

@APP.get("/api/aerial", dependencies=[Depends(auth)])
def aerial(lat:float, lng:float, zoom:int=Query(18,ge=15,le=19), layer:str=Query("orthofoto", pattern="^(orthofoto|map)$")):
    check_coords(lat,lng)
    px,py=world_pixel(lat,lng,zoom)
    x,y=int(px)//256,int(py)//256
    mosaic=Image.new("RGB",(768,768))
    style,ext=("bmaporthofoto30cm","jpeg") if layer=="orthofoto" else ("geolandbasemap","png")
    for dy in range(-1,2):
        for dx in range(-1,2):
            url=f"{TILES}/{style}/normal/google3857/{zoom}/{y+dy}/{x+dx}.{ext}"
            tile=read_image(bounded_get(url,limit=1_000_000))
            if tile.size!=(256,256):
                raise HTTPException(502,"Unexpected tile size")
            mosaic.paste(tile,((dx+1)*256,(dy+1)*256))
    # Exact center, cropped to 512px; attribution is not cropped out.
    cx=256+px%256
    cy=256+py%256
    image=mosaic.crop((round(cx-256),round(cy-256),round(cx+256),round(cy+256)))
    draw=ImageDraw.Draw(image)
    draw.rectangle((0,490,512,512),fill="white")
    draw.text((6,495),"Datenquelle: basemap.at | CC BY 4.0",fill="black")
    return remember(image,{"provider":"basemap.at","license":"CC BY 4.0","attribution":"Datenquelle: basemap.at","source":"https://basemap.at/orthofoto/","lat":lat,"lng":lng,"zoom":zoom,"layer":layer,"meters_per_pixel":round(156543.03392*math.cos(math.radians(lat))/(2**zoom),3),"north_up":True,"center_pixel":[256,256]})

def kv_json(url, params=None):
    try:
        obj=json.loads(bounded_get(url,params,limit=2_000_000))
        if obj.get("status",{}).get("httpCode",200)!=200:
            raise ValueError("provider API error")
        return obj["result"]["data"]
    except (KeyError,ValueError,TypeError):
        raise HTTPException(502,"Unexpected KartaView response")

def distance(lat,lng,lat2,lng2):
    return math.hypot((lat2-lat)*111195,(lng2-lng)*111195*math.cos(math.radians(lat)))

@APP.get("/api/street/nearby", dependencies=[Depends(auth)])
def nearby(lat:float,lng:float,radius:int=Query(250,ge=1,le=500)):
    check_coords(lat,lng)
    records=kv_json(KV,{"lat":lat,"lng":lng,"radius":radius,"zoomLevel":18,"join":"sequence"})
    if not isinstance(records,list):
        raise HTTPException(502,"Unexpected KartaView photo list")
    result=[]
    for record in records:
        try:
            if record.get("visibility","public")!="public" or record.get("status","active")!="active":
                continue
            a,b=float(record["lat"]),float(record["lng"])
            d=distance(lat,lng,a,b)
            pid=str(record["id"])
            if d>radius or not pid.isdigit():
                continue
            result.append({"photo_id":pid,"lat":a,"lng":b,"distance_m":round(d),"heading":record.get("heading"),"shot_date":record.get("shotDate"),"sequence_id":record.get("sequenceId") or (record.get("sequence") or {}).get("id")})
        except (KeyError,ValueError,TypeError):
            continue
    return {"provider":"KartaView","radius_m":radius,"photos":sorted(result,key=lambda r:r["distance_m"])[:8],"note":"No results means no returned public coverage, not proof of no street images."}

def approved_photo(url):
    p=urlsplit(url)
    return p.scheme=="https" and not p.username and not p.password and p.port in (None,443) and bool(re.fullmatch(r"storage\d+\.openstreetcam\.org|cdn\.kartaview\.org",p.hostname or "")) and p.path.startswith("/files/photo/")

@APP.get("/api/street/photo/{photo_id}", dependencies=[Depends(auth)])
def photo(photo_id:str):
    if not re.fullmatch(r"\d{1,20}",photo_id):
        raise HTTPException(422,"Invalid photo id")
    rec=kv_json(KV+photo_id)
    if not isinstance(rec,dict) or rec.get("visibility")!="public" or rec.get("status")!="active" or rec.get("autoImgProcessingStatus")!="FINISHED":
        raise HTTPException(404,"No verified public processed photo")
    url=rec.get("fileurlProc") or rec.get("fileurlTh") or ""
    if not approved_photo(url):
        raise HTTPException(502,"Unapproved photo host")
    image=read_image(bounded_get(url))
    image.thumbnail((1200,900))
    source=f"https://kartaview.org/details/{rec.get('sequenceId','')}/{rec.get('sequenceIndex','')}/"
    attribution=f"KartaView contributors | CC BY-SA 4.0 | Photo {photo_id}"
    author=rec.get("username") or rec.get("userName")
    if author:
        attribution=f"KartaView / {str(author)[:100]} | CC BY-SA 4.0"
    return remember(image,{"provider":"KartaView","license":"CC BY-SA 4.0","attribution":attribution,"source":source,"photo_id":photo_id,"lat":rec.get("lat"),"lng":rec.get("lng"),"heading":rec.get("heading"),"shot_date":rec.get("shotDate"),"modified":"resized JPEG"})

@APP.get("/api/preview/{image_id}", dependencies=[Depends(auth)])
def preview(image_id:str):
    # Small single-response thumbnail for an interactive browser view.
    if not re.fullmatch(r"[a-f0-9]{32}",image_id):
        raise HTTPException(404,"No image")
    with LOCK:
        entry=CACHE.get(image_id)
        if not entry or entry[0]<time.monotonic():
            CACHE.pop(image_id,None)
            raise HTTPException(404,"Image expired")
        raw=entry[1]
    im=read_image(raw)
    original=im.size
    im.thumbnail((720,480))
    for quality in (65,50,35,25):
        buf=io.BytesIO()
        im.save(buf,"JPEG",quality=quality,optimize=True)
        if len(buf.getvalue())<=18000:
            break
    while len(buf.getvalue())>18000:
        im.thumbnail((max(1,int(im.width*0.8)),max(1,int(im.height*0.8))))
        buf=io.BytesIO()
        im.save(buf,"JPEG",quality=30,optimize=True)
    return {"data":base64.b64encode(buf.getvalue()).decode(),"width":im.width,"height":im.height,"original_width":original[0],"original_height":original[1],"mime_type":"image/jpeg"}

@APP.get("/api/image/{image_id}", dependencies=[Depends(auth)])
def image_chunk(image_id:str,offset:int=Query(0,ge=0)):
    if not re.fullmatch(r"[a-f0-9]{32}",image_id):
        raise HTTPException(404,"No image")
    with LOCK:
        entry=CACHE.get(image_id)
        if not entry or entry[0]<time.monotonic():
            CACHE.pop(image_id,None)
            raise HTTPException(404,"Image expired")
        raw=entry[1]
    if offset>=len(raw) or offset%CHUNK:
        raise HTTPException(416,"Invalid offset")
    end=min(offset+CHUNK,len(raw))
    return {"data":base64.b64encode(raw[offset:end]).decode(),"offset":offset,"next_offset":end if end<len(raw) else None,"total":len(raw),"mime_type":"image/jpeg"}

@APP.get("/",response_class=HTMLResponse)
def index():
    return """<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>HausCheck Geo Browser</title><style>body{font:16px system-ui;max-width:680px;margin:40px auto;padding:16px}input,button{padding:10px;font:inherit;width:100%;box-sizing:border-box;margin:5px 0}a{display:block;margin:18px 0}small{color:gray}</style><h1>HausCheck Geo Browser</h1><p>Google Maps und Street View über offizielle Links öffnen. Die automatische Bildanalyse nutzt offene Datenquellen.</p><label>Breitengrad<input id="lat" type="number" step="any" value="46.6953076"></label><label>Längengrad<input id="lng" type="number" step="any" value="15.2798332"></label><button id="go">Kartenlinks erstellen</button><section id="links"></section><p><small>Bild-API nur über authentifizierten HA-MCP-Zugriff. Keine Google-Bildextraktion.</small></p><script>document.getElementById('go').onclick=()=>{const lat=Number(document.getElementById('lat').value),lng=Number(document.getElementById('lng').value);if(!Number.isFinite(lat)||!Number.isFinite(lng)||lat<46.3||lat>49.1||lng<9.4||lng>17.2)return;const center=encodeURIComponent(lat+','+lng);const root=document.getElementById('links');root.replaceChildren();for(const [name,url] of [['Google Maps – Satellit','https://www.google.com/maps/@?api=1&map_action=map&basemap=satellite&zoom=19&center='+center],['Google Street View','https://www.google.com/maps/@?api=1&map_action=pano&viewpoint='+center],['Basemap Orthofoto','https://basemap.at/orthofoto/'],['KartaView','https://kartaview.org/map/']]){const a=document.createElement('a');a.textContent=name;a.href=url;a.target='_blank';a.rel='noopener noreferrer';root.append(a)}};document.getElementById('go').click()</script></html>"""

if __name__=="__main__":
    # Supervisor writes options as root; verify token in memory before dropping UID.
    # HA Ingress is the only exposed route. No HA token, mounts, or capabilities.
    import os
    import uvicorn
    try:
        TOKEN = json.loads(Path("/data/options.json").read_text()).get("api_token", "")
    except (OSError, ValueError):
        TOKEN = ""
    if os.getuid() == 0:
        consent_dir = Path("/data/geo_browser")
        consent_dir.mkdir(mode=0o700, exist_ok=True)
        os.chown(consent_dir, 10001, 10001)
        consent_dir.chmod(0o700)
        os.setgroups([])
        os.setgid(10001)
        os.setuid(10001)
    uvicorn.run(APP,host="0.0.0.0",port=8097,access_log=False)
