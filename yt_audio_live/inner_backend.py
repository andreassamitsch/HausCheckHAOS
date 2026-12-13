"""InnerTubeX bridge. Private, short-lived, validated per-track staging."""
import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

LOG = logging.getLogger(__name__)
MAX_BYTES = 32 * 1024 * 1024
PIN = "96a4731632ef132eee52c8bdfd028c2dd62e194a"


def decode_duration(path, expected):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-xerror", "-loglevel", "error",
         "-protocol_whitelist", "file,pipe", "-i", str(path), "-vn", "-map", "0:a:0",
         "-progress", "pipe:1", "-f", "null", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=45, check=False)
    times = re.findall(r"^out_time_us=(\d+)$", result.stdout.decode("utf-8", "replace"), re.M)
    decoded = int(times[-1]) / 1000000 if times else 0
    if result.returncode or abs(decoded - expected) > max(3, expected * 0.015):
        raise RuntimeError("InnerTubeX audio duration mismatch")
    return round(decoded, 2)


class InnerTubeBackend:
    def __init__(self, executable="/opt/ha-innertubex/bin/ha-innertubex",
                 ttl=900, max_entries=4):
        self.executable = executable
        self.ttl = ttl
        self.max_entries = max_entries
        self.lock = threading.RLock()
        self.capture_lock = threading.Lock()
        self.epoch = 0
        self.directory = tempfile.TemporaryDirectory(prefix="ha-inner-")
        self.root = Path(self.directory.name)
        self.entries = {}
        self.session = None

    def health(self):
        result = subprocess.run([self.executable, "--health"], capture_output=True,
                                timeout=10, check=False)
        return result.returncode == 0 and result.stdout.decode().strip() == "innertubex " + PIN

    def _remove(self, vid):
        entry = self.entries.pop(vid, None)
        if entry:
            Path(entry["path"]).unlink(missing_ok=True)

    def clear(self):
        with self.lock:
            for vid in list(self.entries):
                self._remove(vid)
            self.session = None
            self.epoch += 1

    def _prune(self):
        now = time.monotonic()
        for vid, entry in list(self.entries.items()):
            if now - entry["time"] >= self.ttl:
                self._remove(vid)

    def resolve(self, vid, cookie, *, fresh=False, background=False):
        if not isinstance(vid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            raise ValueError("Invalid video id")
        if (not isinstance(cookie, str) or not 1 <= len(cookie) <= 16384
                or any(c in cookie for c in "\r\n\0")):
            raise RuntimeError("Authenticated music session required")
        session = hashlib.sha256(cookie.encode('utf-8')).digest()
        with self.lock:
            if self.session != session:
                self.clear()
                self.session = session
            epoch = self.epoch
            self._prune()
            if not fresh and vid in self.entries:
                return dict(self.entries[vid])
        # Serialize network captures, not cached reads or active Cast leases.
        if not self.capture_lock.acquire(blocking=not background):
            return None
        try:
            with self.lock:
                if epoch != self.epoch:
                    raise RuntimeError("Music session changed during preparation")
                self._prune()
                if not fresh and vid in self.entries:
                    return dict(self.entries[vid])
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                auth = Path(tmp) / "cookie"
                fd = os.open(auth, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(cookie)
                output = Path(tmp) / "audio"
                started = time.monotonic()
                result = subprocess.run([self.executable, vid, str(auth), str(output)],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, timeout=100, check=False)
                if result.returncode:
                    LOG.warning("innertubex_capture_failed video_id=%s code=%s", vid, result.returncode)
                    raise RuntimeError("InnerTubeX media retrieval failed")
                try:
                    metadata = json.loads(result.stdout.decode().splitlines()[-1])
                    size = output.stat().st_size
                    duration = metadata["duration"]
                    if (metadata["video_id"] != vid or not 0 < size <= MAX_BYTES
                            or metadata["size"] != size or type(duration) is not int
                            or not 1 <= duration <= 900
                            or metadata["transport"] not in ("direct", "sabr")):
                        raise ValueError("Invalid bridge metadata")
                except (ValueError, KeyError, TypeError, IndexError, OSError):
                    raise RuntimeError("Invalid InnerTubeX result") from None
                decoded = decode_duration(output, duration)
                with self.lock:
                    if epoch != self.epoch:
                        raise RuntimeError("Music session changed during preparation")
                    destination = self.root / (vid + ".audio")
                    os.replace(output, destination)
                    os.chmod(destination, 0o600)
                    entry = {"path": str(destination), "duration": duration,
                             "decoded_seconds": decoded, "size": size,
                             "strategy": "innertubex_" + metadata["transport"],
                             "format": str(metadata["itag"]), "time": time.monotonic()}
                    self.entries.pop(vid, None)
                    self.entries[vid] = entry
                    while len(self.entries) > self.max_entries:
                        self._remove(next(iter(self.entries)))
                LOG.info("innertubex_ready video_id=%s transport=%s bytes=%s decoded=%.2f elapsed_ms=%d",
                         vid, metadata["transport"], size, decoded, (time.monotonic()-started)*1000)
                return dict(entry)
        finally:
            self.capture_lock.release()

    @contextlib.contextmanager
    def lease(self, vid, cookie, *, fresh=False):
        # A hard link keeps an in-use file available even during eviction or logout.
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            entry = self.resolve(vid, cookie, fresh=fresh)
            with self.lock:
                # A session change or eviction in this tiny window fails closed.
                if (self.session != hashlib.sha256(cookie.encode("utf-8")).digest()
                        or self.entries.get(vid) != entry):
                    raise RuntimeError("Prepared track expired before playback")
                leased = Path(tmp) / "audio"
                os.link(entry["path"], leased)
            yield {**entry, "path": str(leased)}
