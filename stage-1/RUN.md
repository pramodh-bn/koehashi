# Koehashi Stage 1

One-way voice-to-sign relay service.

## Build

```sh
docker build -t koehashi-stage1 .
```

## Run

```sh
docker run -d -p 8080:8080 -e PORT=8080 -e NAPSTER_API_KEY -e SIGNAPSE_API_KEY -e NAPSTER_BASE_URL -e SIGNAPSE_BASE_URL --name koehashi-stage1 koehashi-stage1
```

Log file: /app/turns.log
