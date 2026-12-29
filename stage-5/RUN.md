# Koehashi Stage 5

One-way voice-to-sign relay service.

## Build

```sh
docker build -t koehashi-stage5 .
```

## Run

```sh
docker run -d -p 8080:8080 -e PORT=8080 -e NAPSTER_API_KEY -e NAPSTER_AGENT_ID -e SIGNAPSE_API_KEY --name koehashi-stage5 koehashi-stage5
```
> Make sure `NAPSTER_AGENT_ID` (the Realtime Omniagent id) is set; without it, session creation fails fast with a clear diagnostic instead of HTTP 400/429.

## Napster face and speech notes
- **Napster live face (WebRTC)**: The page has a **Connect live face** button. On click it loads the official Napster Web SDK (`@touchcastllc/napster-companion-api` v2.0.0, vendored unmodified at `lib/napster-sdk.js`, SHA-256 and provenance in `lib/PROVENANCE.md`, served same-origin) and mounts the agent's live audio/video avatar into the Hearing side. The SDK gets its short-lived token from the same-origin `POST /face-session`; the server calls Napster `POST /public/agents/{agentId}/connections` with `channelType "webrtc"` and returns only the token and connection id — the secret API key never leaves the server. The face is reported live only once the SDK fires `onAvatarReady` and a live remote video track is attached; otherwise the page shows an honest `not available` reason, never a placeholder. The SDK needs an HTTPS (or localhost) page for microphone access and a valid `NAPSTER_AGENT_ID`.
- **External signaling (documented exception)**: after opt-in, the SDK opens a WebRTC signaling websocket to `wss://avatar-signaling.napster.ai`. Nothing external is requested before the click. In deterministic mock mode (mock vendors, or a non-https `NAPSTER_BASE_URL`) the button is disabled and the page never leaves its own origin, so the harness's same-origin auditor is unchanged.
- **Speech-to-text**: The Hearing side has a 🎤 Speak mic control using the browser's native Web Speech API (no API key, no vendor network call). Recognised words are placed into the editable text box; typing always remains the fallback. Unsupported browsers show a hint and keep the typed fallback working.

Log file: /app/turns.log

## Stage 5: scripted simulation (`/stage-5`)
A separate second screen, **a prerecorded simulation — captions are supplied ground truth, not live sign recognition.** Each step plays a labeled sample ASL clip, shows its caption, sends that caption unchanged through the existing `/turns` Napster relay, shows the English output, then relays a scripted hearing reply and plays the Signapse ASL video. The `/` relay screen and live-face behavior are the Stage 4 behavior, unchanged.

The sample clips are **local-only and never committed or published** (`samples/` is git-ignored). Only `sample_manifest.json` (filenames, captions, provenance, SHA-256) ships. On a clean checkout `/stage-5` shows a clear "sample media missing" state. To run it with local media, mount the clips read-only:

```sh
docker run -d -p 8080:8080 -e PORT=8080 -e NAPSTER_API_KEY -e NAPSTER_AGENT_ID -e SIGNAPSE_API_KEY -v "D:/Workspace/koehashi/samples:/app/samples:ro" --name koehashi-stage5 koehashi-stage5
```
(or set `KOEHASHI_SAMPLES_DIR` when running `python server.py`). Then open `http://localhost:8080/stage-5`.

## Napster session capacity (single-flight queue + cooldown)
Napster rate-limits session creation, so this service never starts more than one relay/signing workflow at a time. `POST /turns` always answers `202`; turns run one at a time in submission order, and consecutive Napster sessions (relay turns and the live face's `/face-session`) are spaced by a cooldown. While a turn waits, its JSON carries an honest `queue` object (`status` = `queued` | `waiting_cooldown` | `active` | `done`, `position`, `retry_after_seconds`, `message` "waiting for relay capacity ...") and the Stage 5 screen shows it. The turn `state` keeps the Stage 1 vocabulary (`relaying`/`signing`/`ready`/`failed`).

- `KOEHASHI_NAPSTER_COOLDOWN_SECONDS` sets the spacing in seconds. Default: **25** against the live Napster API, **0** in deterministic mock mode (no artificial waiting).
- This protects against our own bursts only. It does not bypass or hide upstream limits: if Napster still refuses a session, the turn fails with the vendor error as before (one retry, unchanged).
- Stage 5 screen: **Run all steps (relay only, queued)** submits every step back to back in step order and shows each one queued, then relayed in order, word for word.
