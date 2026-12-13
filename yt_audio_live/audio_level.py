"""Receiver-free audio level diagnostics and bounded output attenuation."""
import json
import logging
import secrets
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import math
import os
import re
import subprocess
import threading
from pathlib import Path

class AudioLevel:
    def __init__(self, path="/data/ytmusic-audio-level.json"):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.gain = 0.0
        try:
            self.gain = self.validate(json.loads(self.path.read_text())["gain_db"])
        except (OSError, ValueError, TypeError, KeyError):
            pass

    @staticmethod
    def validate(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("gain_db must be a number between -18 and 0")
        value = float(value)
        if not math.isfinite(value) or not -18 <= value <= 0:
            raise ValueError("gain_db must be between -18 and 0")
        return round(value, 1)

    def set(self, value):
        value = self.validate(value)
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"gain_db": value}, f)
            os.replace(tmp, self.path)
            self.gain = value
        return {"gain_db": value}

    def filter_args(self):
        return ["-af", f"volume={self.gain:.1f}dB"] if self.gain else []

def input_args(url, headers, start=0):
    args = ["ffmpeg", "-hide_banner", "-nostdin"]
    # Use the same end-to-end request headers as the successful source probe.
    # FFmpeg owns Range and connection framing so seeks remain functional.
    excluded = {"host", "range", "connection", "content-length",
                "transfer-encoding", "accept-encoding", "proxy-authorization"}
    forwarded = []
    for name, value in headers.items():
        if (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", name)
                and name.lower() not in excluded
                and isinstance(value, str) and value
                and "\r" not in value and "\n" not in value):
            forwarded.append(f"{name}: {value}\r\n")
    if forwarded:
        args.extend(["-headers", "".join(forwarded)])
    args.extend(["-rw_timeout", "15000000"])
    if start:
        args.extend(["-ss", str(start)])
    return args + ["-i", url, "-vn", "-map", "0:a:0"]

@contextmanager
def audio_input(url, headers, *, renew=None, source_size=None, report=None, chunk_size=256 * 1024):
    """Serve a bounded, seekable stream; refresh an expired source at most twice.

    A replacement must have been validated by the resolver as the same media
    and representation. Verify byte length on every upstream response.
    """
    token = "/" + secrets.token_urlsafe(24)
    chunk_size = max(64 * 1024, min(10 * 1024 * 1024, int(chunk_size)))
    report = report if report is not None else {}
    report.update(failed=False, renewals=0, bytes=0)
    lock = threading.RLock()
    cancelled = threading.Event()
    current = [url, headers, 0]
    known_size = [source_size]
    log = logging.getLogger(__name__)

    def safe_headers(values):
        return {k: v for k, v in values.items()
                if isinstance(k, str) and isinstance(v, str)
                and re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_|~-]+", k)
                and "\r" not in v and "\n" not in v
                and k.lower() not in ("range", "host", "connection", "content-length",
                                      "transfer-encoding", "proxy-authorization", "accept-encoding")}

    def open_range(pos, last):
        transient = 0
        while not cancelled.is_set():
            with lock:
                source, hdr, generation = current
            try:
                return urlopen(Request(source, headers={**safe_headers(hdr),
                                "Accept-Encoding": "identity", "Range": f"bytes={pos}-{last}"}), timeout=12)
            except HTTPError as exc:
                status = exc.code
                exc.close()
                if status in (401, 403, 410) and renew is not None:
                    with lock:
                        if cancelled.is_set():
                            raise RuntimeError("Audio input cancelled")
                        if generation != current[2]:
                            continue
                        if report["renewals"] >= 2 or not known_size[0]:
                            raise RuntimeError("Audio source renewal exhausted") from exc
                        report["renewals"] += 1
                        log.info("audio_source_refresh status=%s offset=%d attempt=%d", status, pos, report["renewals"])
                        replacement = renew(source, known_size[0])
                        if not replacement:
                            raise RuntimeError("No compatible authorized replacement") from exc
                        current[:] = [replacement[0], replacement[1], generation + 1]
                        log.info("audio_source_refreshed offset=%d", pos)
                    continue
                if status not in (408, 429, 500, 502, 503, 504) or transient >= 2:
                    raise
            except (TimeoutError, OSError):
                if transient >= 2:
                    raise
            transient += 1
            if cancelled.wait(0.25 * transient):
                break
        raise RuntimeError("Audio input cancelled")

    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.serve_source(False)

        def do_HEAD(self):
            self.serve_source(True)

        def serve_source(self, head):
            if self.path != token:
                self.send_error(404)
                return
            raw_range = self.headers.get("Range")
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", raw_range or "bytes=0-")
            if not match:
                self.send_error(416)
                return
            pos = int(match[1])
            requested_end = int(match[2]) if match[2] else None
            if requested_end is not None and requested_end < pos:
                self.send_error(416)
                return
            with lock:
                size = known_size[0]
            if size and pos >= size:
                self.send_error(416)
                return
            sent_headers = False
            remaining = None
            try:
                while (remaining is None or remaining > 0) and not cancelled.is_set():
                    last = pos + chunk_size - 1
                    with lock:
                        if known_size[0]:
                            last = min(last, known_size[0] - 1)
                    if requested_end is not None:
                        last = min(last, requested_end)
                    if remaining is not None:
                        last = min(last, pos + remaining - 1)
                    with open_range(pos, last) as upstream:
                        if upstream.status == 206:
                            cr = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", upstream.headers.get("Content-Range", ""))
                            if not cr or int(cr[1]) != pos or int(cr[2]) < pos:
                                raise RuntimeError("Unexpected upstream range")
                            total = int(cr[3])
                            available = int(cr[2]) - pos + 1
                            if int(cr[2]) >= total or int(cr[2]) > last:
                                raise RuntimeError("Invalid upstream range")
                        elif upstream.status == 200 and pos == 0:
                            total = int(upstream.headers.get("Content-Length", "0"))
                            available = total
                        else:
                            raise RuntimeError("Upstream did not honor range")
                        with lock:
                            if total <= 0 or (known_size[0] and known_size[0] != total):
                                raise RuntimeError("Upstream byte length changed")
                            known_size[0] = total
                        if not sent_headers:
                            end = min(total - 1, requested_end if requested_end is not None else total - 1)
                            if total <= pos:
                                self.send_error(416)
                                return
                            remaining = end - pos + 1
                            self.send_response(206 if raw_range else 200)
                            self.send_header("Content-Type", upstream.headers.get("Content-Type", "application/octet-stream"))
                            self.send_header("Content-Length", str(remaining))
                            self.send_header("Accept-Ranges", "bytes")
                            if raw_range:
                                self.send_header("Content-Range", f"bytes {pos}-{end}/{total}")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            sent_headers = True
                            if head:
                                return
                        take = min(available, remaining)
                        # A short upstream read is an error, never a successful EOF.
                        while take:
                            data = upstream.read(min(65536, take))
                            if not data:
                                raise RuntimeError("Truncated upstream response")
                            try:
                                self.wfile.write(data)
                            except (BrokenPipeError, ConnectionResetError):
                                return
                            pos += len(data)
                            remaining -= len(data)
                            take -= len(data)
                            with lock:
                                report["bytes"] += len(data)
            except Exception as exc:
                if cancelled.is_set():
                    return
                with lock:
                    report["failed"] = True
                    report["failure_offset"] = pos
                log.warning("audio_relay_failed type=%s status=%s offset=%d",
                            type(exc).__name__, getattr(exc, "code", None), pos)
                if not sent_headers:
                    self.send_error(502)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    server.daemon_threads = True
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.1), daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}{token}"
    finally:
        cancelled.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def parse_levels(stderr):
    fields = {}
    patterns = {
        "rms_dbfs": r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB",
        "peak_dbfs": r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB",
        "integrated_lufs": r"\bI:\s*(-?\d+(?:\.\d+)?)\s*LUFS",
    }
    for key, pattern in patterns.items():
        matches = re.findall(pattern, stderr)
        if not matches:
            raise RuntimeError("Audio level measurement incomplete")
        fields[key] = float(matches[-1])
    return fields

def measure(url, headers, start, duration, *, renew=None, source_size=None, chunk_size=256 * 1024, local=False):
    report = {}
    source = nullcontext(url) if local else audio_input(url, headers, renew=renew, source_size=source_size, report=report, chunk_size=chunk_size)
    with source as local_url:
        command = input_args(local_url, {}, start)
        # No audio output or retained file; just decode a bounded excerpt.
        command.extend(["-t", str(duration), "-nostats", "-loglevel", "info",
                        "-af", "ebur128=framelog=verbose,volumedetect",
                        "-f", "null", "-"])
        result = subprocess.run(command, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                timeout=45, check=False)
    if result.returncode or report.get('failed'):
        error = re.sub(r"https?://\S+", "[redacted-url]", result.stderr.decode("utf-8", "replace"))
        logging.getLogger(__name__).warning("audio_measure_failed code=%s error=%r", result.returncode, error[-500:])
        raise RuntimeError("Audio level measurement failed")
    return parse_levels(result.stderr.decode("utf-8", "replace"))

def validate_full_audio(url, headers, expected_duration, *, renew=None, source_size=None, chunk_size=256 * 1024):
    """Decode a whole bounded track without playing it or saving audio."""
    if not isinstance(expected_duration, (int, float)) or not 1 <= expected_duration <= 900:
        raise ValueError("Full test requires a known track length of at most 15 minutes")
    report = {}
    with audio_input(url, headers, renew=renew, source_size=source_size, report=report, chunk_size=chunk_size) as local_url:
        command = input_args(local_url, {}) + ["-xerror", "-loglevel", "error", "-nostats",
                   "-progress", "pipe:1", "-f", "null", "-"]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=100, check=False)
    progress = result.stdout.decode("utf-8", "replace")
    times = re.findall(r"^out_time_us=(\d+)$", progress, re.M)
    decoded = int(times[-1]) / 1000000 if times else 0
    if result.returncode or report.get("failed") or decoded < expected_duration - 3:
        logging.getLogger(__name__).warning("full_audio_failed code=%s decoded=%.2f expected=%s offset=%s",
                    result.returncode, decoded, expected_duration, report.get("failure_offset"))
        raise RuntimeError("Incomplete audio decode")
    return {"decoded_seconds": round(decoded, 2), "expected_seconds": expected_duration,
            "bytes_read": report["bytes"], "renewals": report["renewals"]}
