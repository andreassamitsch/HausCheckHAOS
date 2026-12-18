"""Experimental outbound Wyoming -> server-side WebRTC bridge.

Uses the existing HA Live Voice broker and account, never an API-key fallback.
No inbound port. Wyoming itself is unauthenticated/unencrypted: explicitly
enable only for an owner-controlled Echo on a trusted isolated LAN.
"""
import asyncio
import collections
import contextlib
import ipaddress
import json
import math
import secrets
import struct
import threading
import time
from fractions import Fraction

RATE = 16000
FRAME = 640                       # 20 ms of signed little-endian mono PCM
MAX_BUFFER = RATE * 2 * 12         # fail closed instead of truncating speech
CATCHUP_HIGH = RATE * 2 * 300 // 1000
CATCHUP_LOW = RATE * 2 * 80 // 1000
FAST_SAMPLES = 400                # 25 ms -> 20 ms while catching up
QUIET_PEAK = 96                   # conservative near-silence only (~-51 dBFS)
QUIET_MIN_FRAMES = 16             # ignore short pauses (<320 ms)
QUIET_KEEP_FRAMES = 12            # preserve at least 240 ms per quiet run
MAX_HEADER = 8192
MAX_PAYLOAD = 65536
MAX_SESSION = 15 * 60
HOST_NETWORKS = tuple(ipaddress.ip_network(x) for x in
                      ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def validated_host(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in HOST_NETWORKS):
        raise ValueError("Echo address must be an explicit private IPv4 address")
    return str(ip)


def packet(kind, data=None, pcm=b""):
    data = json.dumps(data, separators=(",", ":")).encode() if data is not None else b""
    if len(data) > MAX_HEADER // 2 or len(pcm) > MAX_PAYLOAD:
        raise ValueError("Oversized Wyoming frame")
    h = {"type": kind, "version": "1.5.4"}
    if data:
        h["data_length"] = len(data)
    if pcm:
        h["payload_length"] = len(pcm)
    return json.dumps(h, separators=(",", ":")).encode() + b"\n" + data + pcm


async def read_event(reader):
    raw = await reader.readline()
    if not raw:
        raise EOFError("Echo disconnected")
    if len(raw) > MAX_HEADER or not raw.endswith(b"\n"):
        raise ValueError("Invalid Wyoming header")
    h = json.loads(raw)
    if not isinstance(h, dict) or not isinstance(h.get("type"), str):
        raise ValueError("Invalid Wyoming type")
    n, m = h.get("data_length", 0), h.get("payload_length", 0)
    if (type(n) is not int or type(m) is not int
            or not 0 <= n <= MAX_HEADER // 2 or not 0 <= m <= MAX_PAYLOAD):
        raise ValueError("Invalid Wyoming frame length")
    data = json.loads(await reader.readexactly(n)) if n else h.get("data", {})
    if not isinstance(data, dict):
        raise ValueError("Invalid Wyoming data")
    return h["type"], data, await reader.readexactly(m) if m else b""


async def send(writer, kind, data=None, pcm=b""):
    writer.write(packet(kind, data, pcm))
    await asyncio.wait_for(writer.drain(), 3)


class AudioBuffer:
    def __init__(self):
        self.data = bytearray()
        self.catching_up = False
        self.trimmed_bytes = 0

    def feed(self, pcm):
        if not pcm or len(pcm) % 2:
            raise ValueError("Invalid PCM")
        if len(self.data) + len(pcm) > MAX_BUFFER:
            raise BufferError("Microphone startup buffer exceeded")
        self.data.extend(pcm)

    def take(self):
        chunk = bytes(self.data[:FRAME])
        del self.data[:FRAME]
        return chunk.ljust(FRAME, b"\0")

    @property
    def delay_ms(self):
        return len(self.data) * 1000 // (RATE * 2)

    def trim_quiet(self):
        # Only trim long contiguous near-silence while behind. Preserve speech,
        # short pauses and a quiet tail; never use a loudness-only speech VAD.
        if len(self.data) < CATCHUP_HIGH:
            return 0
        count = 0
        for offset in range(0, min(len(self.data) // FRAME, 100) * FRAME, FRAME):
            frame = self.data[offset:offset + FRAME]
            if any(abs(x) > QUIET_PEAK for (x,) in struct.iter_unpack("<h", frame)):
                break
            count += 1
        if count < QUIET_MIN_FRAMES:
            return 0
        remove = min((count - QUIET_KEEP_FRAMES) * FRAME,
                     ((len(self.data) - CATCHUP_LOW) // FRAME) * FRAME)
        if remove > 0:
            del self.data[:remove]
            self.trimmed_bytes += remove
        return remove

    def take_realtime(self):
        """Bounded 1.25x catch-up; never drop whole speech frames.

        Normal packets are passed through byte for byte. Only a significant
        startup/network backlog triggers temporary input resampling. RTP stays
        at the original 16 kHz/20 ms; output voice is not modified.
        """
        self.trim_quiet()
        size = len(self.data)
        if size >= CATCHUP_HIGH:
            self.catching_up = True
        elif size <= CATCHUP_LOW:
            self.catching_up = False
        if not self.catching_up or size < FAST_SAMPLES * 2:
            return self.take()
        # Average over source intervals (5 samples -> 4), keeping continuity
        # and attenuating high frequencies compared with sample deletion.
        samples = struct.unpack("<400h", self.data[:FAST_SAMPLES * 2])
        del self.data[:FAST_SAMPLES * 2]
        out = []
        for i in range(0, FAST_SAMPLES, 5):
            a, b, c, d, e = samples[i:i+5]
            out.extend(((4*a+b)//5, (3*b+2*c)//5,
                        (2*c+3*d)//5, (d+4*e)//5))
        return struct.pack("<320h", *out)


def audible(pcm, threshold=0.008):
    if not pcm:
        return False
    values = struct.iter_unpack("<h", pcm)
    return math.sqrt(sum(x * x for (x,) in values) / (len(pcm) // 2)) > threshold * 32768


class Activity:
    def __init__(self, now):
        self.last = now
        self.user = self.bot = self.turn = self.busy = False

    def touch(self, now):
        self.last = now

    def event(self, msg, now):
        t = msg.get("type")
        if t == "input_audio_buffer.speech_started":
            self.user = True
        elif t == "input_audio_buffer.speech_stopped":
            self.user = False
        elif t == "output_audio_buffer.started":
            self.bot = True
        elif t in ("output_audio_buffer.stopped", "output_audio_buffer.cleared"):
            self.bot = False
        elif t == "turn.created" and (msg.get("turn") or {}).get("role") == "assistant":
            self.turn = True
        elif t == "turn.done" and (msg.get("turn") or {}).get("role") == "assistant":
            self.turn = False
        elif t not in ("turn.created", "turn.delta", "turn.done",
                        "input_transcript.added", "output_transcript.added",
                        "conversation.item.input_audio_transcription.completed",
                        "conversation.item.input_audio_transcription.delta",
                        "response.output_audio_transcript.delta",
                        "response.output_audio_transcript.done"):
            return
        self.touch(now)

    def expired(self, now, idle):
        # A stale provider flag cannot leave the microphone open indefinitely.
        return (now - self.last >= 120 or
                (not (self.user or self.bot or self.turn or self.busy)
                 and now - self.last >= idle))


class BusyError(Exception):
    pass


def claim(server, sid, offer, cancelled):
    """Use exactly the existing browser broker and mutually exclusive session."""
    with server.LOCK:
        if cancelled.is_set():
            raise BusyError()
        if server.ACTIVE or (server.LOGIN and server.LOGIN.poll() is None):
            raise BusyError()
        if not server.signed_in():
            raise RuntimeError("ChatGPT sign-in required")
        try:
            server.RPC = server.take_broker()
            tid, answer = server.RPC.start(offer, server.OPTIONS["voice"])
            if cancelled.is_set():
                raise BusyError()
            server.ACTIVE = {"id": sid, "user": "echo-bridge", "thread": tid,
                             "seen": time.monotonic(), "conversation": None,
                             "requests": {}}
            return answer
        except BaseException:
            server.stop()
            raise


def owns(server, sid):
    return bool(server.ACTIVE and server.ACTIVE["id"] == sid
                and server.ACTIVE["user"] == "echo-bridge")


def heartbeat(server, sid):
    # A slow household action holds the same lock as the browser handler.
    # Do not let it block the microphone disconnect / inactivity watchdog.
    if not server.LOCK.acquire(blocking=False):
        return True
    try:
        if not owns(server, sid):
            return False
        server.ACTIVE["seen"] = time.monotonic()
        return True
    finally:
        server.LOCK.release()


def release(server, sid):
    with server.LOCK:
        if owns(server, sid):
            server.stop()


def delegate_once(server, sid, item, text):
    with server.LOCK:
        if not owns(server, sid):
            raise RuntimeError("Session ended")
        active = server.ACTIVE
        active["seen"] = time.monotonic()
        if item in active["requests"]:
            return active["requests"][item]
        if len(active["requests"]) >= 100:
            raise RuntimeError("Delegation limit reached")
        # A failed/ambiguous HA action is never automatically repeated.
        active["requests"][item] = {
            "text": "Keine bestätigte Ausführung. Bitte nicht automatisch wiederholen."}
        delegate = getattr(server, "delegate_echo", server.delegate)
        result = delegate(text, active["conversation"])
        active["conversation"] = result.get("conversation_id") or active["conversation"]
        active["requests"][item] = result
        return result


class Session:
    def __init__(self, server, writer):
        self.server = server
        self.writer = writer
        self.sid = secrets.token_urlsafe(24)
        self.cancelled = threading.Event()
        self.buffer = AudioBuffer()
        self.activity = Activity(time.monotonic())
        self.started = self.last_pcm = time.monotonic()
        self.ready = asyncio.Event()
        self.ended = asyncio.Event()
        self.pc = self.dc = None
        self.tasks = set()
        self.output_started = False
        self.output_ready = asyncio.Event()
        self.task_error = None
        self.last_user = ""
        self.seen = set()
        self.first_pcm = False
        self.speech_end = None
        self.turn_audio_pending = False
        self.catchup_logged = False
        self.trimmed_logged = 0

    def timing(self, stage, now=None):
        now = time.monotonic() if now is None else now
        print(f"Echo timing: {stage} {round((now - self.started)*1000)} ms", flush=True)

    def feed(self, data, pcm):
        if (data.get("rate"), data.get("width"), data.get("channels")) != (RATE, 2, 1):
            raise ValueError("Unexpected Echo PCM format")
        self.buffer.feed(pcm)
        self.last_pcm = time.monotonic()
        if not self.first_pcm:
            self.first_pcm = True
            self.timing("first_mic", self.last_pcm)

    def task(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                self.task_error = type(t.exception()).__name__
                print('Echo Live Voice: media/delegation task failed:', self.task_error, flush=True)
                self.ended.set()
        task.add_done_callback(done)
        return task

    def mark_ready(self):
        if (self.pc.connectionState == "connected" and self.dc.readyState == "open"
                and not self.ready.is_set()):
            self.activity.touch(time.monotonic())
            self.ready.set()
            self.timing("media_ready")
            print(f"Echo timing: startup_buffer {self.buffer.delay_ms} ms", flush=True)

    def response(self, item, text):
        if not self.ended.is_set() and self.dc.readyState == "open":
            self.dc.send(json.dumps({
                "type": "delegation.context.append", "delegation_item_id": item,
                "content": [{"type": "input_text", "text": text}]}))

    def event(self, raw):
        if self.ended.is_set() or not isinstance(raw, str) or len(raw) > 65536:
            return
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        now = time.monotonic()
        self.activity.event(msg, now)
        t = msg.get("type")
        if t == "input_audio_buffer.speech_started":
            self.speech_end = None
            self.turn_audio_pending = False
        if (t == "input_audio_buffer.speech_stopped" or
                (t == "turn.done" and (msg.get("turn") or {}).get("role") == "user")):
            if self.speech_end is None:
                self.speech_end = now
                self.turn_audio_pending = True
                self.timing("provider_speech_end", now)
        if t == "error":
            self.ended.set()
        if t == "turn.done" and (msg.get("turn") or {}).get("role") == "user":
            self.last_user = msg["turn"].get("transcript") or self.last_user
        if t == "conversation.item.input_audio_transcription.completed":
            self.last_user = msg.get("transcript") or self.last_user
        if t != "delegation.created":
            return
        obj = msg.get("item") or {}
        item = obj.get("id")
        if not isinstance(item, str) or not 0 < len(item) <= 256 or item in self.seen:
            return
        if len(self.seen) >= 100:
            self.ended.set()
            return
        self.seen.add(item)
        text = "".join(x.get("text", "") for x in (obj.get("content") or [])
                       if isinstance(x, dict) and isinstance(x.get("text"), str)).strip()
        text = text or self.last_user
        if self.activity.busy or not isinstance(text, str) or not 0 < len(text.strip()) <= 4000:
            self.response(item, "Keine Aktion ausgeführt. Bitte erneut fragen.")
            return
        self.activity.busy = True
        self.task(self.handle_delegate(item, text))

    async def handle_delegate(self, item, text):
        started = time.monotonic()
        try:
            result = await asyncio.to_thread(delegate_once, self.server, self.sid, item, text)
            self.response(item, "Ergebnis des Hausassistenten (nicht ergänzen): " + result["text"])
        except Exception:
            self.response(item, "Keine bestätigte Ausführung. Bitte nicht automatisch wiederholen.")
        finally:
            print(f"Echo timing: ha_delegate {round((time.monotonic()-started)*1000)} ms", flush=True)
            self.activity.busy = False
            self.activity.touch(time.monotonic())

    async def playback(self, track):
        from av import AudioResampler
        resampler = AudioResampler(format="s16", layout="mono", rate=RATE)
        preroll = collections.deque(maxlen=5)
        while not self.ended.is_set():
            frame = await track.recv()
            for f in resampler.resample(frame):
                pcm = bytes(f.planes[0])[:f.samples * 2]
                if not pcm:
                    continue
                sound = audible(pcm)
                if sound:
                    now = time.monotonic()
                    self.activity.touch(now)
                    if self.turn_audio_pending:
                        self.turn_audio_pending = False
                        print(f"Echo timing: speech_end_to_remote_audio {round((now-self.speech_end)*1000)} ms", flush=True)
                if not self.output_started:
                    preroll.append(pcm)
                    if not sound:
                        continue
                    await send(self.writer, "audio-start", {"rate": RATE, "width": 2, "channels": 1})
                    self.output_started = True
                    self.output_ready.set()
                    self.timing("first_remote_audio")
                    for chunk in preroll:
                        await send(self.writer, "audio-chunk", {"rate": RATE, "width": 2, "channels": 1}, chunk)
                    preroll.clear()
                else:
                    await send(self.writer, "audio-chunk", {"rate": RATE, "width": 2, "channels": 1}, pcm)

    async def prepare(self):
        # Only gather local ICE candidates and create SDP. No provider session,
        # remote peer, or microphone transmission exists before a local wake.
        if self.pc is not None:
            return
        from aiortc import RTCPeerConnection
        from aiortc.mediastreams import AudioStreamTrack
        from aiortc import RTCConfiguration
        from av import AudioFrame

        session = self
        class Microphone(AudioStreamTrack):
            def __init__(self):
                super().__init__()
                self.pts = 0
                self.clock = None

            async def recv(self):
                if self.clock is None:
                    self.clock = time.monotonic()
                else:
                    self.clock = max(self.clock + 0.02, time.monotonic() - 0.02)
                    await asyncio.sleep(max(0, self.clock - time.monotonic()))
                # Never consume the first command before both media and the data channel are ready.
                pcm = session.buffer.take_realtime() if session.ready.is_set() else bytes(FRAME)
                if session.buffer.trimmed_bytes != session.trimmed_logged:
                    session.trimmed_logged = session.buffer.trimmed_bytes
                    print(f"Echo timing: quiet_removed_total {session.trimmed_logged * 1000 // (RATE * 2)} ms", flush=True)
                if session.buffer.catching_up and not session.catchup_logged:
                    session.catchup_logged = True
                    session.timing("catchup_start")
                elif session.catchup_logged and not session.buffer.catching_up:
                    session.catchup_logged = False
                    session.timing("catchup_complete")
                frame = AudioFrame(format="s16", layout="mono", samples=FRAME // 2)
                frame.planes[0].update(pcm)
                frame.sample_rate = RATE
                frame.pts = self.pts
                frame.time_base = Fraction(1, RATE)
                self.pts += FRAME // 2
                return frame

        try:
            self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            self.pc.addTrack(Microphone())
            self.dc = self.pc.createDataChannel("oai-events")
            self.dc.on("open", self.mark_ready)
            self.dc.on("message", self.event)
            self.dc.on("close", self.ended.set)
            @self.pc.on("connectionstatechange")
            def state_change():
                if self.pc.connectionState in ("failed", "closed"):
                    self.ended.set()
                else:
                    self.mark_ready()
            @self.pc.on("track")
            def track_received(track):
                if track.kind == "audio":
                    self.task(self.playback(track))
            await self.pc.setLocalDescription(await self.pc.createOffer())
        except BaseException:
            if self.pc is not None:
                await self.pc.close()
                self.pc = None
            raise

    def begin(self):
        # The time spent waiting for a wake must not count as conversation time.
        self.started = self.last_pcm = time.monotonic()
        self.activity = Activity(self.started)
        self.timing("wake")

    async def run(self):
        from aiortc import RTCSessionDescription

        start_task = None
        normal = False
        stopped_audio = False
        try:
            await self.prepare()
            self.timing("local_offer_ready")
            start_task = asyncio.create_task(asyncio.to_thread(
                claim, self.server, self.sid, self.pc.localDescription.sdp, self.cancelled))
            answer = await asyncio.shield(start_task)
            self.timing("provider_answer")
            await self.pc.setRemoteDescription(RTCSessionDescription(sdp=answer, type="answer"))
            await asyncio.wait_for(self.ready.wait(), 20)
            last_ping = 0
            idle = int(self.server.OPTIONS["idle_seconds"])
            while not self.ended.is_set():
                now = time.monotonic()
                if now - self.last_pcm > 2.5:  # mute/cancel/disconnect: stop provider capture
                    break
                if now - self.started >= MAX_SESSION or self.activity.expired(now, idle):
                    normal = True
                    break
                if now - last_ping >= 5:
                    if not await asyncio.to_thread(heartbeat, self.server, self.sid):
                        break
                    last_ping = now
                await asyncio.sleep(0.1)
            if normal and self.output_started:
                # The real playback is paced by WebRTC; ten seconds of quiet have elapsed.
                await send(self.writer, "audio-stop")
                stopped_audio = True
            elif normal:
                await send(self.writer, "error", {"code": "stt-no-text-recognized"})
        finally:
            self.cancelled.set()
            self.ended.set()
            # Stop the peer first, and finish the Echo's playback even on an error.
            # Closing the device link then terminates its microphone run.
            tasks = tuple(self.tasks)
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if self.pc is not None:
                await self.pc.close()
            if self.output_started and not stopped_audio and not self.writer.is_closing():
                with contextlib.suppress(Exception):
                    await send(self.writer, "audio-stop")
            self.writer.close()
            if start_task is not None:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await asyncio.shield(start_task)
            await asyncio.to_thread(release, self.server, self.sid)


async def receive_audio(reader, session):
    while True:
        kind, data, pcm = await read_event(reader)
        if kind == "audio-chunk":
            session.feed(data, pcm)
        elif kind in ("played", "run-pipeline", "audio-stop"):
            # Action button / playback finished / unexpected second run: close, not silently reopen.
            return


async def connect_once(server, host, name):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, 16700, limit=MAX_HEADER), 5)
    session = None
    try:
        await send(writer, "describe")
        kind, info, _ = await asyncio.wait_for(read_event(reader), 5)
        sat = info.get("satellite") or {}
        if kind != "info" or sat.get("name") != name:
            raise ValueError("Unexpected Echo identity")
        # Prepare before arming the satellite. The offer is single-use;
        # a new one is created after every session or link failure.
        session = Session(server, writer)
        prep_start = time.monotonic()
        await asyncio.wait_for(session.prepare(), 5)
        print(f"Echo timing: prewarm_local_offer {round((time.monotonic()-prep_start)*1000)} ms", flush=True)
        await send(writer, "run-satellite")
        print("Echo Live Voice: satellite connected (awaiting local wake)", flush=True)
        while True:
            kind, data, _ = await read_event(reader)
            if kind != "run-pipeline":
                continue
            if data.get("start_stage") != "asr":
                raise ValueError("Only local wake word sessions are accepted")
            session.begin()
            rx = asyncio.create_task(receive_audio(reader, session))
            run = asyncio.create_task(session.run())
            try:
                done, _ = await asyncio.wait((rx, run), return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in (rx, run):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(rx, run, return_exceptions=True)
            return
    finally:
        # Also release an unused prepared peer if the Echo disconnects before wake.
        if session is not None and session.pc is not None:
            await session.pc.close()
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def serve(server, host, name):
    delay = 0.5
    while True:
        started = time.monotonic()
        try:
            await connect_once(server, host, name)
            delay = 0.5
            await asyncio.sleep(delay)
        except Exception as exc:
            # No household audio, transcripts, SDP, account details or host in logs.
            print("Echo Live Voice: link closed:", type(exc).__name__, flush=True)
            if time.monotonic() - started > 5:
                delay = 0.5
            await asyncio.sleep(delay)
            delay = min(5, delay * 2)


def start_bridge(server):
    if not server.OPTIONS.get("echo_enabled"):
        return
    try:
        host = validated_host(server.OPTIONS["echo_host"])
        name = server.OPTIONS["echo_name"].strip()
        if not name or len(name) > 128:
            raise ValueError("Missing Echo name")
        import aiortc  # fail before touching the Echo if the dependency is missing
        threading.Thread(target=lambda: asyncio.run(serve(server, host, name)),
                         name="echo-live-voice", daemon=True).start()
    except Exception as exc:
        print("Echo Live Voice: disabled:", type(exc).__name__, flush=True)
