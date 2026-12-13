import tempfile
import unittest
from pathlib import Path
from audio_level import AudioLevel, parse_levels, input_args

class AudioLevelTests(unittest.TestCase):
    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "gain.json"
            a = AudioLevel(p)
            self.assertEqual(a.filter_args(), [])
            a.set(-6.5)
            self.assertEqual(AudioLevel(p).filter_args(), ["-af", "volume=-6.5dB"])

    def test_bounds(self):
        for v in (1, -19, float("nan"), True, "4"):
            with self.assertRaises(ValueError):
                AudioLevel.validate(v)

    def test_measurement_parser(self):
        s = "I: -12.4 LUFS\nmean_volume: -13.1 dB\nmax_volume: -0.5 dB"
        self.assertEqual(parse_levels(s), {"rms_dbfs": -13.1, "peak_dbfs": -.5, "integrated_lufs": -12.4})
        with self.assertRaises(RuntimeError):
            parse_levels("")

    def test_headers(self):
        a = input_args("https://test.invalid/audio", {"User-Agent":"ok", "Referer":"bad\nheader"}, 45)
        self.assertIn("45", a)
        self.assertNotIn("-referer", a)
        self.assertEqual(a[a.index("-headers")+1], "User-Agent: ok\r\n")

    def test_complete_source_headers(self):
        a = input_args("https://test.invalid/audio", {"user-agent":"ua", "Origin":"https://music.youtube.com", "Accept":"*/*", "Range":"bytes=0-1023", "Bad\nHeader":"x", "Referer":"bad\r\nheader"}, 0)
        h = a[a.index("-headers")+1]
        self.assertIn("Origin: https://music.youtube.com\r\n", h)
        self.assertIn("user-agent: ua\r\n", h)
        self.assertIn("Accept: */*\r\n", h)
        self.assertNotIn("Range:", h)
        self.assertNotIn("Bad", h)
        self.assertNotIn("Referer:", h)

    def test_relay_preserves_ranges_and_headers(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from urllib.request import Request, urlopen
        from audio_level import audio_input
        payload = b"0123456789" * 80000
        seen = []
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                lo, hi = map(int, self.headers["Range"][6:].split("-"))
                seen.append((lo, hi, self.headers.get("Origin")))
                hi = min(hi, len(payload)-1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {lo}-{hi}/{len(payload)}")
                self.send_header("Content-Length", str(hi-lo+1))
                self.end_headers()
                self.wfile.write(payload[lo:hi+1])
        server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with audio_input(f"http://127.0.0.1:{server.server_port}/audio", {"Origin":"https://music.youtube.com"}) as local:
                with urlopen(Request(local, headers={"Range":"bytes=100-700000"}), timeout=5) as response:
                    self.assertEqual(response.status, 206)
                    self.assertEqual(response.read(), payload[100:700001])
                    self.assertEqual(response.headers["Content-Range"], f"bytes 100-700000/{len(payload)}")
            self.assertGreater(len(seen), 1)
            self.assertTrue(all(hi-lo < 256*1024 and origin == "https://music.youtube.com" for lo, hi, origin in seen))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)

    def test_relay_renews_at_exact_offset_and_rejects_changed_length(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from urllib.request import urlopen
        from http.client import IncompleteRead
        from audio_level import audio_input
        payload = b"0123456789" * 80000
        seen = []
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                lo, hi = map(int, self.headers["Range"][6:].split("-"))
                seen.append((self.path, lo))
                if self.path == "/old" and lo >= 256*1024:
                    self.send_error(403)
                    return
                size = len(payload) + (1 if self.path == "/different" else 0)
                hi = min(hi, size-1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
                self.send_header("Content-Length", str(hi-lo+1))
                self.end_headers()
                self.wfile.write((payload+b"x")[lo:hi+1])
        server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = f"http://127.0.0.1:{server.server_port}"
        try:
            report = {}
            with audio_input(root+"/old", {}, renew=lambda url, size: (root+"/new", {}), source_size=len(payload), report=report) as local:
                with urlopen(local, timeout=5) as response:
                    self.assertEqual(response.read(), payload)
            self.assertEqual(report["renewals"], 1)
            self.assertFalse(report["failed"])
            self.assertIn(("/new", 256*1024), seen)
            report = {}
            with audio_input(root+"/old", {}, renew=lambda url, size: (root+"/different", {}), source_size=len(payload), report=report) as local:
                with urlopen(local, timeout=5) as response:
                    with self.assertRaises(IncompleteRead):
                        response.read()
            self.assertTrue(report["failed"])
            self.assertEqual(report["failure_offset"], 256*1024)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)

if __name__ == "__main__": unittest.main()
