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
- **Napster live face (WebRTC)**: The page loads the official Napster Web SDK (`@touchcastllc/napster-companion-api`, vendored at `lib/napster-sdk.js`, served same-origin) and mounts the agent's live audio/video avatar into the Hearing side. The browser calls the same-origin `POST /face-session`; the server calls Napster `POST /public/agents/{agentId}/connections` with `channelType "webrtc"` and returns only the short-lived token — the secret API key never leaves the server. The face status stays honest (`connecting…` / `available` / explicit `not available`) until the SDK has genuinely established a session. The avatar appears only when that is real, never a placeholder. The SDK needs an HTTPS (or localhost) page for microphone access and a validated Realtime agent id.
- **Speech-to-text**: The Hearing side has a 🎤 Speak mic control using the browser's native Web Speech API (no API key, no vendor network call). Recognised words are placed into the editable text box; typing always remains the fallback. Unsupported browsers show a hint and keep the typed fallback working.

Log file: /app/turns.log
