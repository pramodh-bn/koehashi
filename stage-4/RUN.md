# Koehashi Stage 1

One-way voice-to-sign relay service.

## Build

```sh
docker build -t koehashi-stage1 .
```

## Run

```sh
docker run -d -p 8080:8080 -e PORT=8080 -e NAPSTER_API_KEY -e NAPSTER_AGENT_ID -e SIGNAPSE_API_KEY --name koehashi-stage1 koehashi-stage1
```
> Make sure `NAPSTER_AGENT_ID` (the Realtime Omniagent id) is set; without it, session creation fails fast with a clear diagnostic instead of HTTP 400/429.

## Napster face and speech notes
- **Napster live face (WebRTC)**: The page has a **Connect live face** button. On click it loads the official Napster Web SDK (`@touchcastllc/napster-companion-api` v2.0.0, vendored unmodified at `lib/napster-sdk.js`, SHA-256 and provenance in `lib/PROVENANCE.md`, served same-origin) and mounts the agent's live audio/video avatar into the Hearing side. The SDK gets its short-lived token from the same-origin `POST /face-session`; the server calls Napster `POST /public/agents/{agentId}/connections` with `channelType "webrtc"` and returns only the token and connection id — the secret API key never leaves the server. The face is reported live only once the SDK fires `onAvatarReady` and a live remote video track is attached; otherwise the page shows an honest `not available` reason, never a placeholder. The SDK needs an HTTPS (or localhost) page for microphone access and a valid `NAPSTER_AGENT_ID`.
- **External signaling (documented exception)**: after opt-in, the SDK opens a WebRTC signaling websocket to `wss://avatar-signaling.napster.ai`. Nothing external is requested before the click. In deterministic mock mode (mock vendors, or a non-https `NAPSTER_BASE_URL`) the button is disabled and the page never leaves its own origin, so the harness's same-origin auditor is unchanged.
- **Speech-to-text**: The Hearing side has a 🎤 Speak mic control using the browser's native Web Speech API (no API key, no vendor network call). Recognised words are placed into the editable text box; typing always remains the fallback. Unsupported browsers show a hint and keep the typed fallback working.

Log file: /app/turns.log
