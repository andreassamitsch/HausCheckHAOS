"""On-demand normal Google Maps browser viewport, not a panorama/tile API."""
from __future__ import annotations
import re
import io
from collections import Counter
from PIL import Image, ImageStat
import json
import os
import tempfile
import subprocess
import select
from contextlib import contextmanager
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

def maps_url(lat,lng,heading,pitch,fov,mode,pano=None):
    center=f"{lat:.7f},{lng:.7f}"
    if mode=="street":
        params={"api":1,"map_action":"pano","viewpoint":center,"heading":heading,"pitch":pitch,"fov":fov}
        if pano:
            params["pano"]=pano
    else:
        params={"api":1,"map_action":"map","center":center,"zoom":19,"basemap":"roadmap" if mode=="coverage" else "satellite"}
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

NO_IMAGES=re.compile(r"Hierzu gibt es keine Street View-Bilder|keine Street.View.Bilder|No Street View imagery|No Street View images",re.I)
PEGMAN=re.compile(r"Street View.Bilder ansehen|Street View.Bilder durchsuchen|Street View.Bilder erkunden|Browse Street View images|Explore Street View|^Street View$",re.I)
LAYERS=re.compile(r"^Ebenen$|^Layers$|^Kartenebenen$",re.I)
MORE=re.compile(r"^Mehr$|^More$",re.I)
def click_visible(page,pattern,timeout=3000):
    try:
        page.get_by_role("button",name=pattern).first.click(timeout=timeout)
        return True
    except BrowserTimeout:
        return False

def enable_coverage(page):
    # Use only visible Maps controls, not hidden coverage/tile endpoints.
    if click_visible(page,PEGMAN):
        return True
    if click_visible(page,LAYERS):
        click_visible(page,MORE,1500)
        if click_visible(page,PEGMAN):
            return True
    return False

def view_status(page,mode,coverage=False,selected=False):
    if consent_host(page.url):
        return "consent_required"
    try:
        if page.get_by_text(NO_IMAGES).first.is_visible():
            return "no_street_view"
    except BrowserTimeout:
        pass
    if mode=="coverage" and not selected:
        return "coverage_control_clicked" if coverage else "coverage_control_unavailable"
    if mode=="street" or selected:
        # Never infer imagery availability from a URL or black viewport.
        return "street_view_unverified"
    return "map_view"

def blank_viewport(raw):
    # Rendering health only: no feature recognition or location inference.
    with Image.open(io.BytesIO(raw)) as im:
        w,h=im.size
        center=im.convert("L").crop((int(w*.24),int(h*.22),int(w*.82),int(h*.80)))
        stat=ImageStat.Stat(center)
        return stat.mean[0]<8 and stat.stddev[0]<8

def render_status(raw,ui_status,street):
    if not street or ui_status=="consent_required":
        return ui_status
    if blank_viewport(raw):
        return "street_view_blank" if ui_status!="no_street_view" else "no_street_view"
    return "street_view_visible_unverified"

@contextmanager
def virtual_display(headed):
    if not headed:
        yield None
        return
    r,w=os.pipe()
    process=None
    try:
        try:
            process=subprocess.Popen(["Xvfb","-displayfd",str(w),"-screen","0","1280x900x24","-nolisten","tcp","-noreset"],pass_fds=(w,),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        finally:
            os.close(w)
        if not select.select([r],[],[],8)[0]:
            raise HTTPException(502,"Virtual display startup timed out")
        number=os.read(r,32).decode().strip()
        if not number.isdigit():
            raise HTTPException(502,"Virtual display startup failed")
        yield ":"+number
    finally:
        os.close(r)
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

def provider_status(raw,ui_status,street,http_errors):
    status=render_status(raw,ui_status,street)
    if street and blank_viewport(raw) and status!="consent_required":
        if any(code in (401,403) and "streetview" in host for (host,code) in http_errors):
            return "provider_access_denied"
        if any(code>=500 for (host,code) in http_errors):
            return "provider_error"
    return status

def capture(lat,lng,heading,pitch,fov,mode,select_x=None,select_y=None,render_wait=8,headed=False,pano=None):
    if not GATE.acquire(blocking=False):
        raise HTTPException(429,"Browser already in use")
    try:
        with virtual_display(headed) as display, sync_playwright() as pw:
            env=dict(os.environ)
            if display:
                env["DISPLAY"]=display
            browser=pw.chromium.launch(executable_path="/usr/bin/chromium",headless=not headed,env=env,chromium_sandbox=True,args=["--disable-dev-shm-usage","--disable-background-networking","--disable-sync","--no-first-run"])
            try:
                context=browser.new_context(viewport={"width":1100,"height":740},locale="de-AT",timezone_id="Europe/Vienna",accept_downloads=False,service_workers="block")
                stored=load_consent()
                if stored:
                    context.add_cookies(stored)
                blocked=Counter()
                failed=Counter()
                http_errors=Counter()
                def route_request(route):
                    if allowed(route.request.url):
                        route.continue_()
                    else:
                        blocked[urlsplit(route.request.url).hostname or "other"]+=1
                        route.abort()
                context.route("**/*",route_request)
                page=context.new_page()
                def on_failed(req):
                    failed[(urlsplit(req.url).hostname or "other",str(req.failure)[:100])]+=1
                def on_response(resp):
                    if resp.status>=400:
                        http_errors[(urlsplit(resp.url).hostname or "other",resp.status)]+=1
                page.on("requestfailed",on_failed)
                page.on("response",on_response)
                url=maps_url(lat,lng,heading,pitch,fov,mode,pano)
                try:
                    page.goto(url,wait_until="domcontentloaded",timeout=20000)
                except BrowserTimeout:
                    pass
                page.wait_for_timeout(2500)
                choice,saved=reject_optional(page,context)
                page.wait_for_timeout(3500)
                coverage=False
                selected=False
                if mode=="coverage" and not consent_host(page.url):
                    coverage=enable_coverage(page)
                    page.wait_for_timeout(2000)
                    if coverage and select_x is not None and select_y is not None:
                        page.mouse.click(select_x,select_y)
                        page.wait_for_timeout(3500)
                        selected=True
                final=page.url
                if not allowed(final):
                    raise HTTPException(502,"Unexpected browser navigation")
                consent=consent_host(final)
                # Full visible viewport, including provider credits and controls.
                raw=page.screenshot(type="jpeg",quality=78,timeout=10000)
                street=mode=="street" or selected
                if street and not consent and blank_viewport(raw) and render_wait:
                    page.wait_for_timeout(render_wait*1000)
                    raw=page.screenshot(type="jpeg",quality=78,timeout=10000)
                final=page.url
                if not allowed(final):
                    raise HTTPException(502,"Unexpected browser navigation")
                ui_status=view_status(page,mode,coverage,selected)
                try:
                    webgl=page.evaluate("() => {try {const c=document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl'));} catch(e) {return false;}}")
                except Exception:
                    webgl=None
                diagnostics={"webgl_available":webgl,"blank_center":blank_viewport(raw),"ui_status":ui_status,"blocked_hosts":[{"host":h,"count":n} for h,n in blocked.most_common(12)],"request_failures":[{"host":k[0],"reason":k[1],"count":n} for k,n in failed.most_common(12)],"http_errors":[{"host":k[0],"status":k[1],"count":n} for k,n in http_errors.most_common(12)]}
                return raw, {"provider":"Google Maps","view_mode":mode,"source":url,"browser_url":final,"browser_title":page.title()[:200],"consent_required":consent,"consent_action":choice,"consent_saved":saved,"consent_restored":bool(stored),"requested_lat":lat,"requested_lng":lng,"heading":heading,"pitch":pitch,"fov":fov,"status":provider_status(raw,ui_status,street,http_errors),"browser_mode":"headed" if headed else "headless","diagnostics":diagnostics,"coverage_control_clicked":coverage,"map_point_selected":selected,"note":"Visible Google Maps interface only; verify coverage and actual panorama from the viewport. No automated coverage extraction."}
            finally:
                browser.close()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502,"Browser failed (sandbox required): "+type(exc).__name__)
    finally:
        GATE.release()
