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
        self.capture_lock = threading.BoundedSemaphore(2)
        self.jobs = {}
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
            for job in self.jobs.values():
                job.cancel.set()
            self.jobs.clear()

    def _prune(self):
        now = time.monotonic()
        for vid, entry in list(self.entries.items()):
            if now - entry["time"] >= self.ttl:
                self._remove(vid)

    def resolve(self, vid, cookie, *, fresh=False, background=False, progress=None):
        if not isinstance(vid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            raise ValueError("Invalid video id")
        if (not isinstance(cookie, str) or not 1 <= len(cookie) <= 16384
                or any(c in cookie for c in "\r\n\0")):
            raise RuntimeError("Authenticated music session required")
        session = hashlib.sha256(cookie.encode('utf-8')).digest()
        with self.lock:
            if progress is not None and (progress.epoch != self.epoch or self.session != session):
                raise RuntimeError("Music session changed")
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
                if progress is not None:
                    progress.output = output
                started = time.monotonic()
                args = [self.executable, vid, str(auth), str(output)]
                if progress is None:
                    result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, timeout=100, check=False)
                else:
                    if progress.cancel.is_set():
                        raise RuntimeError("Audio capture superseded")
                    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE) as process:
                        deadline = time.monotonic() + 100
                        try:
                            while True:
                                if progress.cancel.is_set() or time.monotonic() >= deadline:
                                    raise RuntimeError("Audio capture cancelled or timed out")
                                try:
                                    stdout, stderr = process.communicate(timeout=.15)
                                    result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
                                    break
                                except subprocess.TimeoutExpired:
                                    continue
                        finally:
                            if process.poll() is None:
                                process.kill()
                                process.communicate()
                    if progress.cancel.is_set():
                        raise RuntimeError("Audio capture superseded")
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
                    if epoch != self.epoch or (progress is not None and progress.cancel.is_set()):
                        raise RuntimeError("Music session changed or capture superseded")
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


    def _capture(self, vid, cookie, *, fresh=False, background=False):
        if not isinstance(vid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            raise ValueError("Invalid video id")
        if not isinstance(cookie, str) or not 1 <= len(cookie) <= 16384 or any(x in cookie for x in "\r\n\0"):
            raise RuntimeError("Authenticated music session required")
        session = hashlib.sha256(cookie.encode("utf-8")).digest()
        with self.lock:
            if self.session != session:
                self.clear()
                self.session = session
            self._prune()
            if not fresh and vid in self.entries:
                return dict(self.entries[vid]), None
            key = (self.epoch, vid)
            if key in self.jobs:
                return None, self.jobs[key]
            if background and self.jobs:
                return None, None
            if len(self.jobs) >= 2:
                # The newest explicit selection has priority over obsolete captures.
                # Preserve the most recent other capture until the next stream opens.
                old_key = next(iter(self.jobs))
                old_job = self.jobs.pop(old_key)
                old_job.cancel.set()
                LOG.info("inner_capture_superseded video_id=%s", old_key[1])
            job = CaptureJob(self.epoch)
            self.jobs[key] = job
            def work():
                try:
                    job.result = self.resolve(vid, cookie, fresh=fresh, progress=job)
                except Exception as exc:
                    job.error = type(exc).__name__
                finally:
                    with self.lock:
                        job.done.set()
                        if self.jobs.get(key) is job:
                            self.jobs.pop(key, None)
            threading.Thread(target=work, daemon=True, name="inner-capture").start()
            return None, job

    def _await_ready(self, vid, job):
        deadline = time.monotonic() + 105
        while time.monotonic() < deadline:
            with self.lock:
                if job.epoch != self.epoch or job.cancel.is_set():
                    raise RuntimeError("Music session changed or capture superseded")
            if job.done.is_set():
                if job.error or not job.result:
                    raise RuntimeError("InnerTubeX capture failed")
                return dict(job.result)
            output = job.output
            if output is not None:
                try:
                    marker = json.loads(Path(str(output) + ".ready").read_text())
                    if (marker["video_id"] != vid or not 1 <= marker["duration"] <= 900
                            or marker["transport"] not in ("sabr", "direct")
                            or not 0 < marker["initial_bytes"] <= output.stat().st_size <= MAX_BYTES):
                        raise RuntimeError("Invalid audio readiness marker")
                    LOG.info("inner_initial_buffer video_id=%s resolved_ms=%s ready_ms=%s bytes=%s",
                             vid, marker["resolved_ms"], marker["ready_ms"], marker["initial_bytes"])
                    return {**marker, "path": str(output), "strategy": "innertubex_" + marker["transport"]}
                except FileNotFoundError:
                    pass
            job.done.wait(.05)
        raise RuntimeError("Initial audio buffer timed out")

    def prepare(self, vid, cookie, *, background=False):
        entry, job = self._capture(vid, cookie, background=background)
        if entry is not None:
            return entry
        if background:
            return {"queued": True} if job else None
        return self._await_ready(vid, job)

    @contextlib.contextmanager
    def stream_lease(self, vid, cookie, *, fresh=False):
        entry, job = self._capture(vid, cookie, fresh=fresh)
        if job is not None:
            entry = self._await_ready(vid, job)
        try:
            reader = open(entry["path"], "rb", buffering=0)
        except FileNotFoundError:
            if job is None or not job.done.wait(5) or job.error or not job.result:
                raise
            entry = dict(job.result)
            reader = open(entry["path"], "rb", buffering=0)
        with reader:
            yield {**entry, "reader": reader, "job": job}


class CaptureJob:
    def __init__(self, epoch):
        self.epoch = epoch
        self.output = None
        self.result = None
        self.error = None
        self.done = threading.Event()
        self.cancel = threading.Event()


def progressive_input_args(start=0):
    args = ["ffmpeg", "-hide_banner", "-nostdin", "-probesize", "32768",
            "-analyzeduration", "500000", "-i", "pipe:0"]
    if start:
        args += ["-ss", str(start)]
    return args + ["-vn", "-map", "0:a:0"]


def feed_progressive(entry, pipe, report, stop):
    """Treat temporary EOF on a growing file as waiting, not end of audio."""
    job = entry["job"]
    reader = entry["reader"]
    try:
        while not stop.is_set():
            data = reader.read(65536)
            if data:
                pipe.write(data)
                pipe.flush()
                continue
            if job is None:
                report["input_complete"] = True
                return
            if job.done.wait(.05):
                if job.error or not job.result:
                    report["failed"] = True
                    return
                data = reader.read(65536)
                if data:
                    pipe.write(data)
                    pipe.flush()
                    continue
                report["input_complete"] = True
                return
    except (OSError, ValueError):
        if not stop.is_set():
            report["failed"] = True
    finally:
        try:
            pipe.close()
        except OSError:
            pass
