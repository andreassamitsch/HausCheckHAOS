# HA Live Voice (experimenteller Prototyp)

Standalone HAOS-App für Live-Audio via Codex-WebRTC und die vorhandene Home-Assistant-Conversation-API. Kein Hermes-Agent, keine separate VM, kein API-Key-Fallback. Die bestehenden Assist-Pipelines werden nicht verändert.

## Einrichtung / Test

1. App bauen/installieren, starten und die Weboberfläche ausschließlich via HA-Ingress öffnen (HTTPS für Mikrofon).
2. In der App mit dem eigenen ChatGPT-Konto per Device-Code anmelden. Keine Schlüssel oder Codes in GitHub speichern.
3. Agent-ID in App-Optionen prüfen (Default: conversation.openai_conversation).
4. Gespräch starten, zunächst eine unverbindliche Temperaturabfrage testen; danach Rückfrage, Unterbrechen und Beenden. Automatisches Ende nach konfigurierbarer Inaktivität (10 s).
5. Erst nach erfolgreichem Test einen separaten Dashboard-Link zur App hinzufügen. Der alte Assist-Button bleibt bestehen.

Die App sendet Aufgaben an /api/conversation/process und nutzt die zurückgegebene conversation_id für Folgefragen. WebRTC-Audio läuft direkt zum Anbieter. Codex läuft als separater eingeschränkter Container-Benutzer ohne Supervisor-Token im Prozess-Environment. Die App verwendet den Supervisor-Token serverseitig für den gewählten HA-Agenten. Ingress ist administrativ vorgesehen; die Zugriffsgrenzen sind auf der Zielinstanz zu testen.

## Status

0.1.0 ist ein nicht freigegebener Prototyp. Noch nicht mit realem HAOS, ChatGPT-Konto, Browser/Ingress oder Codex-WebRTC geprüft. Kein automatischer kostenpflichtiger Fallback. Keine Garantie, dass das Abonnement die experimentelle Schnittstelle unterstützt oder dass keine Planlimits erreicht werden. Keine Umgehung von Kontingenten. Manuelles Unterbrechen implementiert; automatisches Barge-in hängt vom Realtime-Protokoll ab und ist zu verifizieren. Audiozeit wird angezeigt, sofern vom Dienst geliefert. Keine verlässliche Restkontingent-Anzeige.

Upstream: https://github.com/Synero/hermes-live-voice, technische Referenz docs/live-voice-recipe.md, Codex CLI 0.172.0. MIT-Lizenz und Copyright siehe LICENSE/NOTICE.md.

### First-command audio (0.1.4)
Only after an explicit conversation launch, supported browsers buffer microphone audio in memory while connecting. A short quiet boundary switches the stream back to live. With sustained noise/speech, replay temporarily accelerates by up to 35% after six seconds to catch up instead of keeping a permanent delay (pitch may change during that fallback). A startup delay longer than 12 seconds aborts rather than truncating a command. Browser audio worklet/autoplay restrictions may require waiting for connection readiness. A local initialized Codex process is prepared without a realtime session; actual latency and usage need a real-device test.

### Recovery 0.1.7
The experimental first-command audio buffer is disabled. Wait for the green ready indicator before speaking. Audio is transmitted via the original direct WebRTC microphone track.


## Echo Dot 2 – experimental live audio bridge (0.1.9)

The optional bridge is off by default. It reuses the already signed-in Codex
WebRTC voice broker and the existing HA conversation agent, without a new API
key or a paid fallback. It makes an outbound connection to one named Echo on
TCP 16700. No new inbound HA port or route is exposed.

The Echo firmware v2026.12.08.160405 explicitly implements duplex only for
Wyoming (`-P wyoming -D`). A second ESPHome voice subscriber is rejected by
the firmware. This prototype therefore requires a temporary switch away from
ESPHome, which can make the current ESPHome device/entities unavailable.
Wyoming is not authenticated or encrypted: only use an isolated trusted LAN
with TCP 16700 restricted to the HA host. Do not expose it to the internet.
The configured IPv4 and satellite name are checks, not authentication.
Do not enable on an untrusted LAN. Keep the hardware microphone mute functional.

Test procedure (not a production rollout):
1. Back up the current Echo's `/data/local/hassmic/hassmic.conf` and export its
   settings. Do not alter the firmware or keys.
2. With the device owner's local USB ADB access, change only `PROTO` to
   `wyoming` and append `-D` to its existing `ARGS`. Keep other settings.
   Disable any automatic Wyoming connection from HA that could claim its
   single subscriber. Reboot the Echo. Restore the original backed-up file
   and reboot to return to ESPHome.
3. Enable `echo_enabled` in the experimental app and set `echo_host` to the
   private fixed Echo IP, `echo_name` to the exact satellite name from HA.
   Leave `voice: sonna`, `idle_seconds: 10` and the existing agent unchanged.
4. Verify a local Hey Jarvis wake, wake tone, actual microphone and returned
   audio, a follow-up without wake word, a harmless HA state query, ten
   seconds of inactivity, physical mute, interruption, reconnect and
   simultaneous tablet-session exclusion. Roll back on any failure.

The bridge bounds the first-command buffer to 12 seconds, accepts only the
local ASR wake pipeline, and closes media and the Wyoming connection on end,
disconnect or loss of microphone frames. It uses a single session shared with
the tablet; the existing tablet session is never silently replaced. The Echo
speaker is fed from the actual WebRTC remote audio track, not a TTS voice.
The experimental firmware keeps one audio playback stream through the
conversation; LED behavior, actual barge-in, NAT/ICE compatibility with the
provider, first-command latency and acoustic echo cancellation must be tested
on the real Echo. The local WebRTC loopback test does not prove provider
compatibility or authorize production deployment.
