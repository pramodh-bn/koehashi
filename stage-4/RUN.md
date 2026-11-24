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

## Honest face and speech notes
- **Napster face**: By default the UI shows an explicit "face not available" state rather than a fake avatar — a real live face requires a validated Napster WebRTC agent session in the browser, which this build does not wire. Only when an operator has actually wired and verified such a session should they set `-e KOEHASHI_FACE_AVAILABLE=1`.
- **Speech-to-text**: The Hearing side has a 🎤 Speak mic control using the browser's native Web Speech API (no API key, no vendor network call). Recognised words are placed into the editable text box; typing always remains the fallback. Unsupported browsers show a hint and keep the typed fallback working.

Log file: /app/turns.log
