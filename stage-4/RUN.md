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
- **Napster live face (WebRTC) — server handoff (wired) + SDK (blocker)**: The service exposes a same-origin `POST /face-session`; the browser calls it (never Napster directly), the server calls Napster `POST /public/agents/{agentId}/connections` with `channelType "webrtc"` and returns only the short-lived token + connection id — the secret API key never leaves the server. The browser then hands that token to an official Napster Web SDK (or a documented native signaling path) mounted into the Hearing side's `#napster-avatar` slot. **Blocker:** the official SDK bundle could not be runtime-verified in this container (no browser session and no valid agent/credentials to confirm the audio/video media track), so no third-party SDK is vendored or auto-loaded. The face stays in an honest `not available` state until an operator supplies a verified SDK on a same-origin path (which sets the `window.napsterCompanionApiSDK` global the page connects with, or a validated native signaling handoff), and only once a real session and media track are genuinely established is the avatar shown — never a placeholder. The SDK needs an HTTPS (or localhost) page for microphone access and a validated Realtime agent id.
- **Speech-to-text**: The Hearing side has a 🎤 Speak mic control using the browser's native Web Speech API (no API key, no vendor network call). Recognised words are placed into the editable text box; typing always remains the fallback. Unsupported browsers show a hint and keep the typed fallback working.

Log file: /app/turns.log
