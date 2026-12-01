"""Short-segment, RAM-only HLS output for long-running Google Cast radio.

Independent FFmpeg process: a stalled HLS encoder must never disrupt
the existing MP3 stream or 48-kHz stereo/RDS tuner path.
"""
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import threading
import time

# Docker maps /dev/shm to tmpfs: segments never touch persistent storage.
ROOT = Path("/dev/shm/hauscheck_sdr_hls")
PLAYLIST = "radio.m3u8"
SEGMENT = re.compile(r"^seg[0-9]{6,12}\.ts$")
PCM_PER_FRAME = 3840   # stereo, signed 16bit, 48 kHz, 20 ms


class HlsStream:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.generation = 0
        self.q = queue.Queue(maxsize=24)
        self.last_error = ""
        self.last_http_at = 0
        self.last_http_path = ""
        self.http_counts = {"playlist": 0, "segment": 0}
        self.start_time = 0

    def _stderr(self, proc, generation):
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    with self.lock:
                        if generation == self.generation:
                            self.last_error = line[:240]
                    print("HLS encoder: " + line[:240], flush=True)
        except (OSError, ValueError):
            pass

    def _writer(self, proc, generation):
        while True:
            with self.lock:
                if generation != self.generation or proc.poll() is not None:
                    return
            try:
                frame = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                proc.stdin.write(frame)
            except (OSError, ValueError, BrokenPipeError):
                return

    def start(self):
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                return
            self.stop()
            self.last_error = ""
            # Clean only our own explicitly named tmpfs directory.
            if not Path("/dev/shm").is_dir():
                self.last_error = "RAM-Dateisystem /dev/shm nicht verfügbar"
                return
            if ROOT.exists():
                shutil.rmtree(ROOT)
            ROOT.mkdir(mode=0o700, parents=True)
            self.generation += 1
            g = self.generation
            self.q = queue.Queue(maxsize=24)
            args = [
                "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "warning",
                "-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "pipe:0",
                "-c:a", "aac", "-b:a", "128k",
                "-f", "hls", "-hls_time", "3", "-hls_list_size", "7",
                "-hls_segment_type", "mpegts",
                "-hls_flags", "delete_segments+omit_endlist",
                "-hls_delete_threshold", "2",
                "-hls_segment_filename", str(ROOT / "seg%08d.ts"),
                str(ROOT / PLAYLIST)
            ]
            self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, bufsize=0
            )
            self.start_time = time.monotonic()
            self.last_http_at = 0
            self.http_counts = {"playlist": 0, "segment": 0}
            threading.Thread(target=self._writer,
                             args=(self.process, g), daemon=True).start()
            threading.Thread(target=self._stderr,
                             args=(self.process, g), daemon=True).start()

    def push(self, frame):
        if len(frame) != PCM_PER_FRAME:
            return
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                return
            try:
                self.q.put_nowait(frame)
            except queue.Full:
                try:
                    self.q.get_nowait()
                    self.q.put_nowait(frame)
                except (queue.Empty, queue.Full):
                    pass

    def ready(self, timeout=0.0):
        deadline = time.monotonic() + max(timeout, 0)
        while True:
            with self.lock:
                ok = bool(self.process and self.process.poll() is None)
            if ok and (ROOT / PLAYLIST).is_file():
                try:
                    contents = (ROOT / PLAYLIST).read_text("utf-8")
                    if "#EXTINF:" in contents and ".ts" in contents:
                        return True
                except OSError:
                    pass
            if not ok or time.monotonic() >= deadline:
                return False
            time.sleep(0.1)

    def serve(self, name):
        if name != PLAYLIST and not SEGMENT.fullmatch(name):
            return None
        path = ROOT / name
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not raw or len(raw) > 5_000_000:
            return None
        with self.lock:
            self.last_http_at = time.monotonic()
            self.last_http_path = name
            kind = "playlist" if name == PLAYLIST else "segment"
            self.http_counts[kind] += 1
        return raw

    def status(self):
        with self.lock:
            active = bool(self.process and self.process.poll() is None)
            age = time.monotonic() - self.last_http_at if self.last_http_at else None
            return {
                "active": active,
                "ready": self.ready(),
                "last_error": self.last_error,
                "http_age_s": round(age, 1) if age is not None else None,
                "http_counts": dict(self.http_counts),
                "last_http_path": self.last_http_path,
                "ram_files": len(list(ROOT.glob("*.ts"))) if ROOT.exists() else 0
            }

    def stop(self):
        with self.lock:
            self.generation += 1
            proc = self.process
            self.process = None
            if proc:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1)
                for stream in (proc.stdin, proc.stderr):
                    try:
                        if stream:
                            stream.close()
                    except (ValueError, OSError):
                        pass
            self.q = queue.Queue(maxsize=24)
            if ROOT.exists():
                shutil.rmtree(ROOT, ignore_errors=True)
