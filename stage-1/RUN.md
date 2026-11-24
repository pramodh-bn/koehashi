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

Log file: /app/turns.log
