"""On-demand normal Google Maps browser viewport, not a panorama/tile API."""
from __future__ import annotations
import re
import json
import os
import tempfile
import time
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit, urlencode
from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout
from fastapi import HTTPException

GATE=Lock()
DOMAINS=("google.com","google.at","gstatic.com","googleapis.com","googleusercontent.com","ggpht.com")
def allowed(url):
    try:
        p=urlsplit(url)
        h=p.hostname or ""
        return p.scheme=="https" and p.port in (None,443) and not p.username and not p.password and any(h==x or h.endswith("."+x) for x in DOMAINS)
    except ValueError:
        return False

def maps_url(lat,lng,heading,pitch,fov,mode):
    center=f"{lat:.7f},{lng:.7f}"
    if mode=="street":
        params={"api":1,"map_action":"pano","viewpoint":center,"heading":heading,"pitch":pitch,"fov":fov}
    else:
        params={"api":1,"map_action":"map","center":center,"zoom":19,"basemap":"satellite"}
    return "https://www.google.com/maps/@?"+urlencode(params)

CONSENT_FILE=Path("/data/geo_browser/consent.json")
CONSENT_NAMES={"SOCS","CONSENT"}
def consent_host(url):
    return urlsplit(url).hostname in ("consent.google.com","consent.google.at")

def consent_cookies(cookies):
    # Only the consent choice; no account, tracking or browsing history.
    now=time.time()
    return [c for c in cookies if isinstance(c,dict)
        and c.get("name") in CONSENT_NAMES
        and c.get("domain","").lstrip(".") in ("google.com","google.at","consent.google.com","consent.google.at","www.google.com","www.google.at")
        and isinstance(c.get("value"),str) and len(c["value"])<4096
        and c.get("secure") is True
        and (c.get("expires",-1)==-1 or c.get("expires",0)>now)]

def load_consent():
    try:
        return consent_cookies(json.loads(CONSENT_FILE.read_text()))
    except (OSError,ValueError,TypeError):
        return []

def save_consent(cookies):
    selected=consent_cookies(cookies)
    if not selected:
        return False
    try:
        with tempfile.NamedTemporaryFile(mode="w",dir=CONSENT_FILE.parent,delete=False) as tmp:
            name=tmp.name
            json.dump(selected,tmp)
        os.replace(name,CONSENT_FILE)
        return True
    except OSError:
        return False

def reject_optional(page,context):
    if not consent_host(page.url):
        return "not_required",False
    try:
        button=page.get_by_role("button",name=re.compile(r"^(Alle ablehnen|Reject all)$",re.I)).first
        button.click(timeout=6500)
        page.wait_for_url(lambda url: not consent_host(url),timeout=12000,wait_until="domcontentloaded")
    except BrowserTimeout:
        return "dialog_remaining",False
    if not allowed(page.url) or consent_host(page.url):
        return "dialog_remaining",False
    return "rejected_optional",save_consent(context.cookies())

def capture(lat,lng,heading,pitch,fov,mode):
    if not GATE.acquire(blocking=False):
        raise HTTPException(429,"Browser already in use")
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path="/usr/bin/chromium",headless=True,chromium_sandbox=True,args=["--disable-dev-shm-usage","--disable-background-networking","--disable-sync","--no-first-run"])
            try:
                context=browser.new_context(viewport={"width":1100,"height":740},locale="de-AT",timezone_id="Europe/Vienna",accept_downloads=False,service_workers="block")
                stored=load_consent()
                if stored:
                    context.add_cookies(stored)
                context.route("**/*",lambda route:route.continue_() if allowed(route.request.url) else route.abort())
                page=context.new_page()
                url=maps_url(lat,lng,heading,pitch,fov,mode)
                try:
                    page.goto(url,wait_until="domcontentloaded",timeout=20000)
                except BrowserTimeout:
                    pass
                page.wait_for_timeout(2500)
                choice,saved=reject_optional(page,context)
                page.wait_for_timeout(3500)
                final=page.url
                if not allowed(final):
                    raise HTTPException(502,"Unexpected browser navigation")
                consent=consent_host(final)
                # Full visible viewport, including provider credits and controls.
                raw=page.screenshot(type="jpeg",quality=78,timeout=10000)
                return raw, {"provider":"Google Maps","view_mode":mode,"source":url,"browser_url":final,"browser_title":page.title()[:200],"consent_required":consent,"consent_action":choice,"consent_saved":saved,"consent_restored":bool(stored),"requested_lat":lat,"requested_lng":lng,"heading":heading,"pitch":pitch,"fov":fov,"status":"viewport_only","note":"Actual panorama coverage and camera position not verified; screenshot may show consent or a map. On-demand browser display only."}
            finally:
                browser.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502,"Browser failed (sandbox required): "+type(exc).__name__)
    finally:
        GATE.release()
