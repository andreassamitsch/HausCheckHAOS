import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from inner_backend import InnerTubeBackend, PIN, CaptureJob, feed_progressive
import threading
import io
import time

class InnerBackendTests(unittest.TestCase):
    def setUp(self):
        self.backend = InnerTubeBackend(executable="fake", max_entries=1)
        self.addCleanup(self.backend.directory.cleanup)

    def fake_run(self, args, **kwargs):
        if args[1] == "--health":
            return subprocess.CompletedProcess(args, 0, ("innertubex "+PIN+"\n").encode(), b"")
        self.assertEqual(len(args), 4)
        self.assertNotIn("SAPISID=secret", args)
        auth = Path(args[2])
        self.assertEqual(auth.stat().st_mode & 0o777, 0o600)
        self.assertEqual(auth.read_text(), "SAPISID=secret")
        output = Path(args[3])
        output.write_bytes(b"audio")
        return subprocess.CompletedProcess(args, 0, json.dumps({
            "video_id": args[1], "duration": 120, "size": 5,
            "transport": "sabr", "itag": 251}).encode(), b"")

    @patch("inner_backend.decode_duration", return_value=120.0)
    def test_lease_survives_eviction_and_clear(self, decode):
        with patch("inner_backend.subprocess.run", side_effect=self.fake_run) as run:
            self.assertTrue(self.backend.health())
            with self.backend.lease("abcdefghijk", "SAPISID=secret") as entry:
                leased = Path(entry["path"])
                self.assertEqual(leased.read_bytes(), b"audio")
                self.backend.resolve("abcdefghijk", "SAPISID=secret")
                self.assertEqual(run.call_count, 2)
                self.backend.resolve("abcdefghijl", "SAPISID=secret")
                self.backend.clear()
                self.assertEqual(leased.read_bytes(), b"audio")
            self.assertFalse(leased.exists())
            self.assertFalse(self.backend.entries)

    @patch("inner_backend.decode_duration", side_effect=RuntimeError("short audio"))
    def test_incomplete_capture_not_cached(self, decode):
        with patch("inner_backend.subprocess.run", side_effect=self.fake_run):
            with self.assertRaises(RuntimeError):
                self.backend.resolve("abcdefghijk", "SAPISID=secret")
        self.assertFalse(self.backend.entries)
        self.assertEqual(list(self.backend.root.iterdir()), [])

    def test_no_anonymous_or_invalid_session(self):
        with patch("inner_backend.subprocess.run") as run:
            with self.assertRaises(RuntimeError):
                self.backend.resolve("abcdefghijk", "")
            with self.assertRaises(RuntimeError):
                self.backend.resolve("abcdefghijk", "a=b\nc=d")
            run.assert_not_called()

    @patch("inner_backend.decode_duration", return_value=120.0)
    def test_cached_track_read_does_not_wait_for_other_capture(self, decode):
        with patch("inner_backend.subprocess.run", side_effect=self.fake_run):
            self.backend.resolve("abcdefghijk", "SAPISID=secret")
            with self.backend.capture_lock, self.backend.capture_lock:
                with self.backend.lease("abcdefghijk", "SAPISID=secret") as entry:
                    self.assertEqual(Path(entry["path"]).read_bytes(), b"audio")
                self.assertIsNone(self.backend.resolve("abcdefghijl", "SAPISID=secret", background=True))

    @patch("inner_backend.decode_duration", return_value=120.0)
    def test_logout_during_capture_does_not_publish_old_session(self, decode):
        def run(args, **kwargs):
            result = self.fake_run(args, **kwargs)
            self.backend.clear()
            return result
        with patch("inner_backend.subprocess.run", side_effect=run):
            with self.assertRaises(RuntimeError):
                self.backend.resolve("abcdefghijk", "SAPISID=secret")
        self.assertFalse(self.backend.entries)

    def test_progressive_waits_for_more_bytes(self):
        job = CaptureJob(0)
        source = self.backend.root / "growing"
        source.write_bytes(b"first")
        class Sink(io.BytesIO):
            def close(self):
                pass
        sink = Sink()
        report = {}
        with source.open("rb", buffering=0) as reader:
            worker = threading.Thread(target=feed_progressive, args=({"reader": reader, "job": job}, sink, report, threading.Event()))
            worker.start()
            for _ in range(100):
                if sink.getvalue() == b"first":
                    break
                time.sleep(.01)
            self.assertEqual(sink.getvalue(), b"first")
            self.assertTrue(worker.is_alive())
            with source.open("ab") as out:
                out.write(b"second")
            job.result = {"duration": 120}
            job.done.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertEqual(sink.getvalue(), b"firstsecond")
        self.assertTrue(report["input_complete"])

    def test_new_selection_supersedes_old_capture_when_slots_full(self):
        from unittest.mock import patch
        from inner_backend import CaptureJob
        import hashlib
        cookie = "SAPISID=secret"
        self.backend.session = hashlib.sha256(cookie.encode()).digest()
        old = CaptureJob(self.backend.epoch)
        recent = CaptureJob(self.backend.epoch)
        self.backend.jobs[(self.backend.epoch, "abcdefghijk")] = old
        self.backend.jobs[(self.backend.epoch, "abcdefghijl")] = recent
        with patch("inner_backend.threading.Thread"):
            _, newest = self.backend._capture("abcdefghijm", cookie)
        self.assertTrue(old.cancel.is_set())
        self.assertFalse(recent.cancel.is_set())
        self.assertFalse(newest.cancel.is_set())
        self.assertEqual(len(self.backend.jobs), 2)

if __name__ == "__main__":
    unittest.main()
