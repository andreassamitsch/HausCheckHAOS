"""YouTube Music metadata/catalog adapter; no media-stream extraction here."""
import json
import logging
import re
import threading
import time
import unicodedata
import math
from ytmusicapi import YTMusic, setup
from ytmusicapi.helpers import get_authorization, initialize_headers

LOG = logging.getLogger("yt_audio_live.catalog")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,200}$")
LIKED_PLAYLIST = "LM"


def checked_video_id(value):
    if not isinstance(value, str) or not VIDEO_ID_RE.fullmatch(value):
        raise ValueError("video_id must be exactly 11 YouTube ID characters")
    return value


def checked_playlist_id(value):
    if value != LIKED_PLAYLIST and (not isinstance(value, str) or not PLAYLIST_ID_RE.fullmatch(value)):
        raise ValueError("Invalid playlist_id")
    return value


def _duration(value):
    if isinstance(value, int) and value >= 0:
        return value
    if not isinstance(value, str):
        return None
    try:
        total = 0
        for part in value.split(":"):
            total = total * 60 + int(part)
        return total if 0 < total < 24 * 3600 else None
    except ValueError:
        return None


def track_thumbnail(item, vid):
    """Use the YouTube Music artwork; fall back to a thumbnail for exact IDs."""
    entries = item.get("thumbnails") or []
    if isinstance(entries, dict):
        entries = entries.get("thumbnails") or []
    if not entries and isinstance(item.get("thumbnail"), dict):
        entries = item["thumbnail"].get("thumbnails") or []
    if isinstance(entries, list):
        for entry in reversed(entries):
            if isinstance(entry, dict):
                url = entry.get("url")
                if isinstance(url, str) and url.startswith("https://") and len(url) < 1024:
                    return url
    return "https://i.ytimg.com/vi/" + vid + "/hqdefault.jpg"


def search_key(value):
    value = unicodedata.normalize("NFKD", str(value or "").casefold())
    return " ".join(re.findall(r"\w+", "".join(ch for ch in value if not unicodedata.combining(ch))))


def view_count(value):
    if isinstance(value, (int, float)):
        return max(0, value)
    value = str(value or "").lower().strip()
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*(mrd|mio|tsd|[kmb])?\b", value)
    if not match:
        return 0
    number, unit = match.groups()
    if unit:
        return float(number.replace(",", ".")) * {"k": 1e3, "tsd": 1e3, "m": 1e6, "mio": 1e6, "b": 1e9, "mrd": 1e9}[unit]
    return int(re.sub(r"\D", "", number) or 0)


def rank_song_results(term, shelves, count):
    """Combine the provider's general relevance, song shelf and popularity."""
    q = search_key(term)
    items = {}
    popularity = {}
    for source, rows in shelves:
        for index, raw in enumerate(rows):
            if not isinstance(raw, dict):
                continue
            track = normalize_track(raw)
            if not track:
                continue
            title, artist = search_key(track["title"]), search_key(track["artist"])
            identity = (title, artist)
            views = view_count(raw.get("views") or raw.get("viewCount"))
            popularity[identity] = max(popularity.get(identity, 0), views)
            if source == "videos":
                continue
            relevance = {"general": 38, "public": 42, "songs": 24}.get(source, 15) / (1 + index * .15)
            if str(raw.get("category") or "").casefold() in ("top result", "top-ergebnis", "top resultate", "top result"):
                relevance += 15
            existing = items.get(track["video_id"])
            if existing is None:
                items[track["video_id"]] = (track, relevance, {source})
            else:
                old, score, sources = existing
                if source not in sources:
                    items[track["video_id"]] = (old, max(score, relevance) + min(score, relevance) * .22, sources | {source})
    ranked = []
    for track, relevance, _ in items.values():
        title, artist = search_key(track["title"]), search_key(track["artist"])
        if title == q:
            match = 24
        elif title.startswith(q + " "):
            match = 18
        elif all(word in (title + " " + artist).split() for word in q.split()):
            match = 10
        else:
            match = 0
        views = popularity.get((title, artist), 0)
        # Popular recordings should beat obscure covers with similar names,
        # without outranking clearly unrelated search matches.
        pop = min(45, max(0, math.log10(max(1, views)) - 3) * 9)
        ranked.append((relevance + match + (pop if match else 0), track))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    distinct = []
    seen = set()
    for _, track in ranked:
        identity = (search_key(track["title"]), search_key(track["artist"]))
        if identity in seen:
            continue
        seen.add(identity)
        distinct.append(track)
        if len(distinct) >= count:
            break
    return distinct


def normalize_track(item):
    if not isinstance(item, dict):
        return None
    vid = item.get("videoId")
    if not isinstance(vid, str) or not VIDEO_ID_RE.fullmatch(vid):
        return None
    artists = item.get("artists") or []
    if isinstance(artists, list):
        artist = ", ".join(x.get("name", "") for x in artists
                           if isinstance(x, dict) and x.get("name"))
    elif isinstance(artists, str):
        artist = artists
    else:
        artist = ""
    if not artist and isinstance(item.get("artist"), str):
        artist = item["artist"]
    duration = item.get("duration_seconds")
    if not isinstance(duration, int):
        duration = _duration(item.get("duration") or item.get("length"))
    return {
        "video_id": vid, "title": str(item.get("title") or vid),
        "artist": artist, "duration_seconds": duration,
        "album": (item.get("album") or {}).get("name", "") if isinstance(item.get("album"), dict)
                 else str(item.get("album") or ""),
        "thumbnail": track_thumbnail(item, vid),
    }


def normalize_playlist(item):
    if not isinstance(item, dict):
        return None
    pid = item.get("playlistId") or item.get("id") or item.get("browseId")
    if isinstance(pid, str) and pid.startswith("VL"):
        pid = pid[2:]
    if not isinstance(pid, str) or not PLAYLIST_ID_RE.fullmatch(pid):
        return None
    covers = item.get("thumbnails") or []
    if isinstance(covers, dict):
        covers = covers.get("thumbnails") or []
    cover_url = ""
    if isinstance(covers, list):
        for image in reversed(covers):
            if isinstance(image, dict) and isinstance(image.get("url"), str):
                if image["url"].startswith("https://"):
                    cover_url = image["url"]
                    break
    return {"playlist_id": pid, "title": str(item.get("title") or pid),
            "count": item.get("count") or item.get("trackCount"),
            "thumbnail": cover_url}



def parse_netscape_cookies(raw):
    """Convert a local YTDLnis/Netscape export into YTMusic headers and yt-dlp jar.

    Some Android WebViews use microseconds since 1601 for expiries, rather
    than Unix seconds; normalize those values without persisting credentials
    anywhere except the Home Assistant app private data directory.
    """
    jar = ["# Netscape HTTP Cookie File\n"]
    selected = {}
    for line in raw.splitlines():
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        fields = line.split("\t")
        if len(fields) != 7:
            continue
        domain, subdomains, path, secure, expiry, name, value = fields
        if domain.lstrip(".").lower() not in ("youtube.com", "music.youtube.com"):
            continue
        if subdomains not in ("TRUE", "FALSE") or secure not in ("TRUE", "FALSE"):
            continue
        if not path.startswith("/") or len(path) > 512:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name):
            continue
        if not value or len(value) > 4096 or any(ch in value for ch in "\r\n\t"):
            continue
        try:
            expiration = int(expiry)
        except ValueError:
            continue
        if expiration >= 10**15:
            # Chromium/WebView: microseconds since 1601-01-01 UTC.
            expiration = expiration // 1_000_000 - 11_644_473_600
        elif expiration >= 10**12:
            # Some exporters use Unix milliseconds.
            expiration //= 1000
        if expiration < 0 or expiration > 4_102_444_800:
            continue
        if expiration and expiration <= int(time.time()):
            continue
        jar.append("\t".join((domain, subdomains, path, secure,
                              str(expiration), name, value)) + "\n")
        # Prefer the most recent YouTube-domain cookie for duplicate names.
        selected[name] = value
    sapisid = selected.get("__Secure-3PAPISID")
    if not sapisid:
        raise ValueError("YouTube-Cookies enthalten kein __Secure-3PAPISID")
    headers = dict(initialize_headers())
    headers.update({
        "Cookie": "; ".join(f"{name}={value}" for name, value in selected.items()),
        "X-Goog-AuthUser": "0",
        "x-origin": "https://music.youtube.com",
        "Authorization": get_authorization(
            sapisid + " https://music.youtube.com"),
    })
    return headers, "".join(jar)


class Catalog:
    def __init__(self, auth_json=""):
        self.lock = threading.RLock()
        self.authenticated = False
        self.auth_headers = {}
        self.cookie_jar = None
        auth = None
        if auth_json and auth_json.strip():
            try:
                if auth_json.lstrip().startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
                    auth, self.cookie_jar = parse_netscape_cookies(auth_json)
                else:
                    try:
                        auth = json.loads(auth_json)
                    except json.JSONDecodeError:
                        # Also accept raw /browse request headers.
                        auth = json.loads(setup(headers_raw=auth_json))
                if not isinstance(auth, dict):
                    raise ValueError("Browser headers must be a JSON object")
                auth = {str(k): v for k, v in auth.items() if isinstance(v, str)}
                cookies = next((v for k, v in auth.items() if k.lower() == "cookie"), "")
                if not cookies:
                    raise ValueError("Cookie header missing")
                self.auth_headers = auth
                self.authenticated = True
            except (ValueError, TypeError) as exc:
                raise ValueError("Invalid YTMusic browser credentials: " + str(exc)) from exc
        self.api = YTMusic(auth=auth, language="de", location="AT")
        self.public_api = YTMusic(language="de", location="AT")
        self.suggestion_api = YTMusic(language="de", location="AT")
        self.suggestion_lock = threading.Lock()
        self.suggestion_cache = {}
        LOG.info("catalog_started authenticated=%s", self.authenticated)

    def suggestions(self, query):
        if not isinstance(query, str):
            return []
        query = query.strip()[:150]
        if len(query) < 2:
            return []
        key = query.casefold()
        with self.suggestion_lock:
            now = time.monotonic()
            cached = self.suggestion_cache.get(key)
            if cached and now - cached[0] < 180:
                return list(cached[1])
            rows = self.suggestion_api.get_search_suggestions(query)
            result = list(dict.fromkeys(s.strip()[:150] for s in rows
                           if isinstance(s, str) and s.strip()))[:8]
            if len(self.suggestion_cache) >= 100:
                self.suggestion_cache.pop(next(iter(self.suggestion_cache)))
            self.suggestion_cache[key] = (now, result)
            return result

    def search(self, query, kind="songs", limit=10):
        if not isinstance(query, str) or not (1 <= len(query.strip()) <= 150):
            raise ValueError("Query must contain 1-150 characters")
        if kind not in ("songs", "videos", "playlists",
                        "featured_playlists", "community_playlists", "radios"):
            raise ValueError("kind must be songs, videos, playlists or radios")
        term = query.strip()
        count = max(1, min(int(limit), 30))
        with self.lock:
            search_kind = "songs" if kind == "radios" else kind
            raw = self.api.search(term, filter=search_kind, limit=max(count, 20) if kind == "songs" else count)
            if kind == "songs":
                shelves = [("songs", raw)]
                for source, api, filter_name in (("general", self.api, None), ("public", self.public_api, None), ("videos", self.public_api, "videos")):
                    try:
                        rows = api.search(term, filter=filter_name, limit=20)
                        if source != "videos":
                            rows = [r for r in rows if r.get("resultType") in ("song", "video")]
                        shelves.append((source, rows))
                    except Exception as exc:
                        LOG.info("search_shelf_unavailable source=%s type=%s", source, type(exc).__name__)
                tracks = rank_song_results(term, shelves, count)
                if tracks:
                    return tracks
                raw = self.api.search(term, filter="videos", limit=count)
        normalize = normalize_playlist if "playlist" in kind else normalize_track
        return [t for r in raw if (t := normalize(r)) is not None][:count]

    def playlist(self, playlist_id, limit=100):
        checked_playlist_id(playlist_id)
        if playlist_id == LIKED_PLAYLIST and not self.authenticated:
            raise ValueError("YouTube Music account not linked")
        with self.lock:
            if playlist_id == LIKED_PLAYLIST:
                raw = self.api.get_liked_songs(limit=max(1, min(int(limit), 500)))
            else:
                raw = self.api.get_playlist(playlist_id, limit=max(1, min(int(limit), 500)))
        tracks = [t for r in raw.get("tracks", []) if (t := normalize_track(r)) is not None]
        return {"playlist_id": playlist_id,
                "title": ("Mag ich – Lieblingssongs" if playlist_id == LIKED_PLAYLIST
                          else str(raw.get("title") or playlist_id)),
                "tracks": tracks[:max(1, min(int(limit), 500))]}

    def library_playlists(self, limit=30):
        if not self.authenticated:
            raise ValueError("YouTube Music account not linked; public playlists work without login")
        with self.lock:
            raw = self.api.get_library_playlists(limit=max(1, min(int(limit), 100)))
        playlists = [p for r in raw if (p := normalize_playlist(r)) is not None]
        return ([{"playlist_id": LIKED_PLAYLIST, "title": "Mag ich – Lieblingssongs",
                  "count": None, "thumbnail": "", "liked": True}]
                + [p for p in playlists if p["playlist_id"] != LIKED_PLAYLIST])

    def radio(self, video_id, limit=25):
        checked_video_id(video_id)
        with self.lock:
            result = self.api.get_watch_playlist(videoId=video_id, radio=True,
                                                 limit=max(5, min(int(limit), 50)))
        seen = {video_id}
        tracks = []
        for raw in result.get("tracks", []):
            track = normalize_track(raw)
            if track and track["video_id"] not in seen:
                tracks.append(track)
                seen.add(track["video_id"])
        return tracks
