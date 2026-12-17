import asyncio
import json
import struct
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import echo_bridge as bridge


class WireTests(unittest.IsolatedAsyncioTestCase):
    async def test_binary_round_trip(self):
        reader = asyncio.StreamReader(limit=bridge.MAX_HEADER)
        reader.feed_data(bridge.packet("audio-chunk", {"rate": 16000}, b"\x00\n\xff\x00"))
        reader.feed_data(bridge.packet("played"))
        self.assertEqual(await bridge.read_event(reader),
                         ("audio-chunk", {"rate": 16000}, b"\x00\n\xff\x00"))
        self.assertEqual(await bridge.read_event(reader), ("played", {}, b""))

    async def test_reject_oversized_and_negative(self):
        for size in (-1, 10000000, True, "4"):
            reader = asyncio.StreamReader()
            reader.feed_data(json.dumps({"type": "audio-chunk", "payload_length": size}).encode() + b"\n")
            with self.assertRaises(ValueError):
                await bridge.read_event(reader)

    async def test_closed_link(self):
        reader = asyncio.StreamReader()
        reader.feed_eof()
        with self.assertRaises(EOFError):
            await bridge.read_event(reader)


class BufferTests(unittest.TestCase):
    def test_fifo_and_silence(self):
        b = bridge.AudioBuffer()
        raw = bytes([12, 0]) * 500
        b.feed(raw)
        self.assertEqual(b.take(), raw[:640])
        self.assertEqual(b.take(), raw[640:] + bytes(280))
        self.assertEqual(b.take(), bytes(640))

    def test_bounded_buffer(self):
        b = bridge.AudioBuffer()
        b.feed(bytes(bridge.MAX_BUFFER))
        with self.assertRaises(BufferError):
            b.feed(b"\x00\x00")
        with self.assertRaises(ValueError):
            b.feed(b"x")

    def test_audio_level(self):
        self.assertFalse(bridge.audible(bytes(640)))
        self.assertTrue(bridge.audible(struct.pack("<h", 2000) * 320))

    def test_private_explicit_host(self):
        self.assertEqual(bridge.validated_host("192.168.1.210"), "192.168.1.210")
        for host in ("127.0.0.1", "8.8.8.8", "echo.local", "169.254.1.1", "::1"):
            with self.assertRaises(ValueError):
                bridge.validated_host(host)


class ActivityTests(unittest.TestCase):
    def test_ten_seconds_after_speech(self):
        a = bridge.Activity(0)
        a.event({"type": "input_audio_buffer.speech_started"}, 9)
        self.assertFalse(a.expired(20, 10))
        a.event({"type": "input_audio_buffer.speech_stopped"}, 21)
        a.event({"type": "output_audio_buffer.started"}, 22)
        self.assertFalse(a.expired(40, 10))
        a.event({"type": "output_audio_buffer.stopped"}, 41)
        self.assertFalse(a.expired(50.9, 10))
        self.assertTrue(a.expired(51, 10))

    def test_stale_flags_and_busy(self):
        a = bridge.Activity(0)
        a.busy = True
        self.assertFalse(a.expired(11, 10))
        self.assertTrue(a.expired(120, 10))


class OwnershipTests(unittest.TestCase):
    def server(self):
        server = SimpleNamespace(LOCK=threading.RLock(), ACTIVE=None, LOGIN=None, RPC=None,
                                 OPTIONS={"voice": "sonna"}, signed_in=lambda: True)
        server.take_broker = Mock(return_value=SimpleNamespace(start=Mock(return_value=("thread", "sdp"))))
        def stop():
            server.ACTIVE = server.RPC = None
        server.stop = Mock(side_effect=stop)
        server.delegate = Mock(return_value={"text": "OK", "conversation_id": "c1"})
        return server

    def test_tablet_session_not_replaced(self):
        s = self.server()
        s.ACTIVE = {"id": "tablet", "user": "admin"}
        with self.assertRaises(bridge.BusyError):
            bridge.claim(s, "echo", "offer", threading.Event())
        bridge.release(s, "echo")
        self.assertEqual(s.ACTIVE["id"], "tablet")
        s.take_broker.assert_not_called()
        s.stop.assert_not_called()

    def test_voice_claim_and_dedup(self):
        s = self.server()
        self.assertEqual(bridge.claim(s, "echo", "offer", threading.Event()), "sdp")
        s.RPC.start.assert_called_once_with("offer", "sonna")
        self.assertTrue(bridge.heartbeat(s, "echo"))
        self.assertEqual(bridge.delegate_once(s, "echo", "1", "Temperatur")["text"], "OK")
        self.assertEqual(bridge.delegate_once(s, "echo", "1", "Temperatur")["text"], "OK")
        s.delegate.assert_called_once_with("Temperatur", None)
        self.assertEqual(s.ACTIVE["conversation"], "c1")
        bridge.release(s, "echo")
        self.assertIsNone(s.ACTIVE)

    def test_cancel_before_claim_and_no_signin(self):
        s = self.server()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(bridge.BusyError):
            bridge.claim(s, "echo", "offer", cancel)
        s.signed_in = lambda: False
        with self.assertRaises(RuntimeError):
            bridge.claim(s, "echo", "offer", threading.Event())
        s.take_broker.assert_not_called()

    def test_unknown_ha_action_not_replayed(self):
        s = self.server()
        bridge.claim(s, "echo", "offer", threading.Event())
        s.delegate.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            bridge.delegate_once(s, "echo", "1", "Licht")
        self.assertIn("Keine bestätigte", bridge.delegate_once(s, "echo", "1", "Licht")["text"])
        s.delegate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
