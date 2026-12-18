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

    def test_catchup_drains_backlog_and_returns_to_original_rate(self):
        b = bridge.AudioBuffer()
        frame = struct.pack("<320h", *range(320))
        b.feed(frame * 50)  # 1000 ms behind
        for _ in range(220):
            b.feed(frame)
            self.assertEqual(len(b.take_realtime()), bridge.FRAME)
        self.assertLessEqual(b.delay_ms, 80)
        b.feed(frame)
        self.assertEqual(b.take_realtime(), frame)
        self.assertFalse(b.catching_up)

    def test_catchup_preserves_constant_level_and_frame_size(self):
        b = bridge.AudioBuffer()
        b.feed(struct.pack("<h", -1234) * 6000)
        before = len(b.data)
        self.assertEqual(b.take_realtime(), struct.pack("<h", -1234) * 320)
        self.assertEqual(before - len(b.data), 800)

    def test_no_resampling_when_live(self):
        b = bridge.AudioBuffer()
        frame = struct.pack("<320h", *range(320))
        b.feed(frame * 4)
        self.assertEqual(b.take_realtime(), frame)
        self.assertFalse(b.catching_up)

    def test_trim_long_quiet_preserves_speech_and_short_pause(self):
        b = bridge.AudioBuffer()
        quiet = bytes(bridge.FRAME)
        speech = struct.pack("<h", 500) * 320
        b.feed(quiet * 50 + speech * 10)
        self.assertEqual(b.trim_quiet(), 38 * bridge.FRAME)
        self.assertEqual(bytes(b.data), quiet * 12 + speech * 10)
        self.assertEqual(b.trim_quiet(), 0)
        self.assertEqual(b.trimmed_bytes, 38 * bridge.FRAME)
        b = bridge.AudioBuffer()
        b.feed(quiet * 10 + speech * 40)
        self.assertEqual(b.trim_quiet(), 0)

    def test_quiet_trimming_does_not_run_on_live_audio(self):
        b = bridge.AudioBuffer()
        b.feed(bytes(bridge.FRAME) * 4)
        self.assertEqual(b.trim_quiet(), 0)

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



class MemoryWriter:
    def __init__(self):
        self.packets = []
        self.closed = False

    def write(self, data):
        if self.closed:
            raise ConnectionError("closed")
        self.packets.append(data)

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    def is_closing(self):
        return self.closed


class MediaLoopbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_prewarm_does_not_open_provider_or_capture(self):
        server = SimpleNamespace(take_broker=Mock(), ACTIVE=None)
        writer = MemoryWriter()
        session = bridge.Session(server, writer)
        try:
            await session.prepare()
            pc = session.pc
            offer = pc.localDescription.sdp
            self.assertIn("m=audio", offer)
            self.assertIn("a=candidate:", offer)
            self.assertIsNone(pc.remoteDescription)
            self.assertFalse(session.ready.is_set())
            self.assertEqual(len(session.buffer.data), 0)
            self.assertEqual(writer.packets, [])
            server.take_broker.assert_not_called()
            session.started -= 1000
            session.begin()
            self.assertLess(time.monotonic() - session.started, 1)
            await session.prepare()
            self.assertIs(session.pc, pc)
            self.assertEqual(pc.localDescription.sdp, offer)
        finally:
            if session.pc is not None:
                await session.pc.close()

    async def test_bidirectional_media_and_delegation(self):
        # No OpenAI account or real HA action is used in this test.
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
        from aiortc.mediastreams import AudioStreamTrack
        from av import AudioResampler
        import math

        loop = asyncio.get_running_loop()
        remote = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        got_mic = asyncio.Event()
        got_response = asyncio.Event()
        channels = []
        consumers = []
        tone = b"".join(struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * i / 16000)))
                        for i in range(320))

        class Tone(AudioStreamTrack):
            async def recv(self):
                frame = await super().recv()
                # The aiortc base track may use 8 kHz, not the Echo's 16 kHz.
                pcm = b"".join(struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * i / frame.sample_rate)))
                               for i in range(frame.samples))
                frame.planes[0].update(pcm.ljust(frame.planes[0].buffer_size, bytes(1)))
                return frame

        @remote.on("track")
        def receive(track):
            async def consume():
                rs = AudioResampler(format="s16", layout="mono", rate=16000)
                while True:
                    for frame in rs.resample(await track.recv()):
                        pcm = bytes(frame.planes[0])[:frame.samples * 2]
                        if bridge.audible(pcm):
                            got_mic.set()
            consumers.append(asyncio.create_task(consume()))

        @remote.on("datachannel")
        def datachannel(channel):
            channels.append(channel)
            @channel.on("message")
            def message(raw):
                obj = json.loads(raw)
                if (obj.get("type") == "delegation.context.append"
                        and obj.get("delegation_item_id") == "test-item"
                        and "Testantwort" in obj["content"][0]["text"]):
                    got_response.set()

        async def answer(offer):
            await remote.setRemoteDescription(RTCSessionDescription(sdp=offer, type="offer"))
            remote.addTrack(Tone())
            await remote.setLocalDescription(await remote.createAnswer())
            return remote.localDescription.sdp

        def start(offer, voice):
            self.assertEqual(voice, "sonna")
            sdp = asyncio.run_coroutine_threadsafe(answer(offer), loop).result(timeout=15)
            return "test-thread", sdp

        server = SimpleNamespace(LOCK=threading.RLock(), ACTIVE=None, LOGIN=None, RPC=None,
                                 OPTIONS={"voice": "sonna", "idle_seconds": 10},
                                 signed_in=lambda: True)
        server.take_broker = Mock(return_value=SimpleNamespace(start=start))
        server.delegate = Mock(return_value={"text": "Testantwort", "conversation_id": "test-conversation"})
        def stop():
            server.ACTIVE = server.RPC = None
        server.stop = stop
        writer = MemoryWriter()
        session = bridge.Session(server, writer)

        async def feed():
            while not session.ended.is_set():
                session.feed({"rate": 16000, "width": 2, "channels": 1}, tone)
                await asyncio.sleep(.02)

        await session.prepare()
        prepared = session.pc
        server.take_broker.assert_not_called()
        session.begin()
        run = asyncio.create_task(session.run())
        feeding = asyncio.create_task(feed())
        try:
            await asyncio.wait_for(session.ready.wait(), 15)
            self.assertIs(session.pc, prepared)
            server.take_broker.assert_called_once()
            await asyncio.wait_for(got_mic.wait(), 5)
            self.assertTrue(channels)
            event = {"type": "delegation.created", "item": {"id": "test-item",
                      "content": [{"text": "Wie warm ist es?"}]}}
            channels[0].send(json.dumps(event))
            await asyncio.wait_for(got_response.wait(), 5)
            channels[0].send(json.dumps(event))
            await asyncio.sleep(.2)
            server.delegate.assert_called_once_with("Wie warm ist es?", None)
            try:
                await asyncio.wait_for(session.output_ready.wait(), 5)
            except TimeoutError:
                self.fail('No remote audio; task error: ' + str(session.task_error))
            session.ended.set()
            await asyncio.wait_for(run, 10)
            self.assertIsNone(server.ACTIVE)
            self.assertTrue(writer.closed)
            self.assertTrue(any(b'"type":"audio-start"' in p for p in writer.packets))
            self.assertTrue(any(b'"type":"audio-chunk"' in p for p in writer.packets))
            self.assertTrue(any(b'"type":"audio-stop"' in p for p in writer.packets))
        finally:
            session.ended.set()
            feeding.cancel()
            if not run.done():
                run.cancel()
            await asyncio.gather(run, feeding, return_exceptions=True)
            for task in consumers:
                task.cancel()
            if consumers:
                await asyncio.gather(*consumers, return_exceptions=True)
            await remote.close()


if __name__ == "__main__":
    unittest.main()
