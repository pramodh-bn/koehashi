# Koehashi — Stage 1: one-way voice-to-sign loop

This stage defines the initial service: a hearing person speaks (or types) a
message for the Deaf person on the other side of the call, the Napster
Omniagent relays that message by voice — speaking the hearing person's words,
word for word, adding nothing of its own — and the relayed message is rendered
as an American Sign Language video by Signapse SignStream. It is the solid half
of Koehashi — the part that does not depend on any unverified vendor access —
and on its own it is already a complete, submittable entry.

Koehashi is a relay, not an answering machine. The agent never answers a
question, never explains, never summarizes. It carries one person's words to
the other person, in the other person's language.

Build from the supplied requirements. Vendor documentation is the authority for that
vendor's wire format (endpoints, headers, request shapes); this specification is the
authority for this service's behaviour. Do not invent a vendor endpoint. Where this
spec names a vendor behaviour, read the vendor's docs at build time and follow them.

Hosted only. No local models anywhere in this service.

## 1. Scope

One **turn** is one message in the call: the hearing person gives the service
a message for the Deaf person (typed text, or voice through the Napster agent
session); the Napster Omniagent relays it, speaking the hearing person's words
in its own voice; the relayed text is sent to Signapse SignStream, which
returns a sign-language video of that message; the service serves the relayed
text, the voice relay, and the sign video together.

The following apply to all operations:

1. Every sign video the service serves is output Signapse generated for the exact
   relayed text it is shown with. No placeholder video, stock clip, or video generated
   for different text is ever served as a turn's signing.
2. The service never claims a turn is signed while its video is still generating, and
   never claims signing is live or instant. Signapse takes about 15 seconds per
   message; the turn is turn-based by design.
3. No API key, token, or credential ever appears in client-side code, in the
   repository, in logs the service writes, or in a response body.
4. Signing is AI-generated with no human check (Signapse's own terms). The service
   presents it as a translation aid, never as a certified interpretation.
5. The service makes no provider call for a read. Only a turn makes provider calls.

Out of scope for this stage: sign-to-text (Stage 2, gated on §8), the polished
conversation UI (Stage 3), and submission artefacts (Stage 4).

## 2. Delivery and deployment

Deliver an HTTP service, a `Dockerfile` and a `RUN.md` with a command that builds and
starts the service without manual setup. Language, framework and storage are
unrestricted. The service also serves one minimal demo page (a single static page is
enough) that shows a turn — the input, the relayed text, and the sign video playing —
so the loop can be watched without any other tool.

The submitted `Dockerfile` is built and started, and only its HTTP behaviour is
exercised. The image must run on its own with `-e PORT=<port>` and a port mapping.
All runtime dependencies and initialisation must work within that single container.

### Vendor access

Two vendors are used in this stage. A third is tested here and used from Stage 2.

| Vendor | Used for | Key |
|---|---|---|
| Napster API | The Omniagent: listens, thinks, speaks; gives the agent a video face | `NAPSTER_API_KEY`, from the Napster dashboard (Keys, under Build). Requests carry it as the `X-Api-Key` header. Server side only, never in client code. |
| Signapse SignStream | Text to sign-language video (ASL) | `SIGNAPSE_API_KEY`, from the Signapse developer console. Confirm the exact key name and header from the Signapse docs at build time; the docs are the authority. |
| Sign-Speak API | Sign-to-English recognition — **tested in this stage (§8), used from Stage 2** | `SIGN_SPEAK_API_KEY`, only if the §8 test obtains one. Free sign-up; no published price. |

Napster pricing, verified from its docs: a Realtime agent on Napster's managed
infrastructure costs $0.0583 per minute while the agent is running ($0.01 per minute
with the caller's own credentials). The $250 in Napster API credits from a complete
Ignite entry covers this stage's usage many times over. Signapse SignStream costs
$2.00 per minute of signed output (up to 200 minutes a month), with 60 free seconds
per week through SignStream Chat. A 3-minute demo needs roughly $1–2 of signing.

### Resource limits

| Limit | Value |
|---|---|
| CPU | 2 vCPU |
| Memory | 3 GiB |
| Start to first healthy response | 60 s |
| Concurrent turns | up to 10 in flight |
| Per-request timeout | 30 s, except a turn creation, which returns at once and is polled (§3.3) |
| Outbound network at run time | only the vendor endpoints this specification lists |

## 3. Runtime contract

### 3.1 Listening

Listen on `0.0.0.0` using the `PORT` environment variable, default `8080`.

### 3.2 Health

```http
GET /health  ->  200  {"status": "ok"}
```

Return 200 once the service can serve requests, within 60 seconds of container start.
`/health` makes no provider call.

### 3.3 Turns

```http
POST /turns
Content-Type: application/json

{ "input": "Hi Maya, are you free for lunch on Saturday?" }

->  202
{
  "turn_id": "t_1",
  "state": "relaying",
  "input": "Hi Maya, are you free for lunch on Saturday?",
  "relay_text": null,
  "sign": { "status": "not_started", "video_url": null },
  "cost": { "napster_minutes": 0, "signapse_seconds": 0 }
}
```

Creating a turn starts the Napster agent session for that turn and returns at once.
The caller then polls the turn. The agent's relayed text appears first; the sign video
follows once Signapse has generated it (about 15 seconds).

```http
GET /turns/{turn_id}

->  200
{
  "turn_id": "t_1",
  "state": "ready",
  "input": "Hi Maya, are you free for lunch on Saturday?",
  "relay_text": "Hi Maya, are you free for lunch on Saturday?",
  "sign": { "status": "ready", "video_url": "/turns/t_1/sign.mp4" },
  "cost": { "napster_minutes": 0.4, "signapse_seconds": 8 },
  "created_at": "2026-11-22T10:00:00-05:00"
}
```

- `state` is `relaying` while the agent has not relayed the message, `signing` while the message
  is being signed, `ready` when the sign video is served, and `failed` when a vendor
  call failed after one retry (§5).
- `sign.status` is `not_started`, `generating`, `ready`, or `failed`, independently
  of the turn state.
- `video_url` is a URL this service serves. The bytes it serves are the video
  Signapse returned for this turn's `relay_text`, stored by the service. The service
  never redirects a client to a vendor URL, and never serves a video generated for
  another turn's text.
- A turn's `input` is 1 to 1,000 characters. Anything else is 422
  `validation_failed`.
- `GET /turns/{turn_id}` for an unknown id is 404 `not_found`.
- Voice input is accepted through the same Napster agent session where the Napster
  docs provide it; typed input is the path the acceptance checks (§11) use, because
  it is deterministic without a microphone. Both paths produce the same turn shape.

### 3.4 Demo page

```http
GET /  ->  200, HTML
```

One page. It lets a visitor type a message for the Deaf person, shows the agent's relayed text when it
arrives, shows a "signing…" state while the video generates, and plays the sign
video when it is ready. It contains no API key and makes no vendor call directly;
every vendor call goes through this service.

### 3.5 Conventions

- Requests and responses are `application/json; charset=utf-8`.
- Timestamps in responses are RFC 3339 with an explicit offset.
- Unknown fields in a request body are ignored, never an error.
- IDs are opaque strings of at most 64 characters. Their format is yours.

## 4. Model

### Turns

A turn is the unit of work — one message in the call. It holds its input, the agent's relayed text, the sign video,
and its cost. Turns are listed newest first:

```http
GET /turns?limit=50&offset=0

->  200  { "turns": [ { "turn_id", "state", "input", "relay_text",
                        "sign": { "status", "video_url" },
                        "cost": { "napster_minutes", "signapse_seconds" },
                        "created_at" } ],
           "has_more": false }
```

`limit` defaults to 50, range 1 to 200. `offset` defaults to 0.

### Cost

`cost.napster_minutes` is the agent-session minutes Napster billed for this turn, as
reported by the Napster API or measured by the service from session start to end.
`cost.signapse_seconds` is the seconds of signed output Signapse billed for this
turn. Both are 0 until the vendor reports them. The service keeps a running total per
turn and never charges a turn for another turn's usage.

## 5. Errors

Every 4xx and 5xx response carries this body:

```json
{ "error": { "code": "not_found", "message": "human readable, any wording" } }
```

Use the specified HTTP status and `code`. The human-readable `message` may use any
wording.

| Status | `code` | When |
|---|---|---|
| 400 | `malformed_request` | Unparseable body, or a field of the wrong JSON type |
| 404 | `not_found` | No such turn |
| 422 | `validation_failed` | A required field is missing, or a stated rule is violated with no more specific code |
| 502 | `provider_unavailable` | A vendor call failed after one retry; the vendor is named in `message` |

A vendor failure never becomes a 500 from this service and never loses the turn: the
turn is recorded with `state: "failed"` and `sign.status: "failed"` (or the sign leg
left at the status it reached), and the service stays up and serving. A vendor that
answers with an error costs nothing to retry once; a second failure is the failure
recorded for the turn.

## 6. The Napster leg

The agent runs on the Napster API as a **Realtime** Omniagent: one model listens,
thinks, and speaks in a single step. Use Napster's managed infrastructure with the
default provider (Azure OpenAI) unless the implementer records a concrete reason to
use Cascade instead. The agent is created from the dashboard key; the key sets the
architecture and the per-minute rate.

The agent's system prompt is exactly this text:

> You are Koehashi, a relay interpreter in a call between a hearing person
> and a Deaf person. Repeat exactly what the hearing person said — word for
> word, in plain short sentences, never more than 40 words per message —
> because every message will be translated into sign language, and long
> sentences sign badly. Do not answer questions. Do not add your own words,
> explanations, or summaries. Do not use idioms, sarcasm, or wordplay. If
> the hearing person's words are unclear, say exactly: "I didn't catch that
> — please say it again."

A turn's session is opened when the turn is created and closed when the turn reaches
`ready` or `failed`. Sessions are not shared between turns. Turns are messages in
one call; the call screen that holds them together is Stage 3.

## 7. The Signapse leg

The relayed text of a ready turn is sent to the Signapse SignStream API, which returns
a sign-language video. The language is **ASL** (American Sign Language), not BSL.
The request carries the relayed text exactly as the agent spoke it — no rewriting,
shortening, or paraphrasing before signing, because the video must match the message
the hearing person spoke.

- The sign request starts only after `relay_text` is final.
- Generation takes about 15 seconds. The service polls the vendor or awaits its
  callback as the vendor's docs provide; it never blocks a turn-creation response
  on generation.
- A sign request that fails is retried once. A second failure marks the sign leg
  `failed` and the turn `failed` (§5); the relayed text and the Napster leg are still
  kept on the turn record.
- The video is stored by the service and served from `video_url` (§3.3). The service
  keeps the vendor's response for the turn (request text, video reference, billed
  seconds) in its own log, so the reviewer can check that the video matches the text.

## 8. The Sign-Speak key test (gate for Stage 2)

Before any Stage 2 work, the implementer runs this test. It takes at most 30
minutes. Do not spend longer on it; the fallback in §9 stands either way.

1. Sign up for Sign-Speak (free) and obtain an API key. The API docs are at
   https://app.theneo.io/sign-speak/sign-speak-api — REST and WebSockets, billed
   per second of input after a trial period. The docs publish no price, quota,
   or free tier, and applications are reviewed case-by-case — so whether a fresh
   account receives a working recognition key is what this test establishes.
2. Send one short pre-recorded ASL clip: one simple sentence, a few seconds, well
   lit, hands and face in frame.
3. Record the outcome in `KEY_TEST.md` in the stage folder, with these fields and
   nothing else decided by opinion:

```markdown
# Sign-Speak key test — <date>
- key_obtained: yes / no
- text_returned: yes / no
- text_correct: yes / no / not_applicable
- text_returned_was: "<the exact text, or none>"
- minutes_spent: <number, 30 or less>
- verdict: pass / fail
```

- **pass** means a key was obtained, text came back, and the text is the sentence
  signed in the clip. Stage 2 then builds the sign-to-text leg on the Sign-Speak API.
- **fail** means any of those did not happen. Stage 2 is skipped. The fallback in
  §9 stands, and Stage 3 builds on the one-way loop.

Do not quote Sign-Speak's vendor accuracy claims (BLEU 55.1 / 60, or any similar
figure) anywhere in this service, its docs, or the submission. They are unverified,
with no published method.

## 9. Fallback (applies whatever §8 says)

The one-way loop in this stage is itself a complete entry. If the §8 test fails, the
demo additionally shows the sign-to-text direction with a pre-recorded ASL clip
captioned by Sign-Speak's SignCaption tool (upload an ASL video, receive captions),
so the direction is shown, just not live. The demo never presents a captioned clip
as a live recognition.

## 10. Cost budget

| Item | Cap for this stage's checks |
|---|---|
| Signapse SignStream | $5 total, including the demo script (Appendix A). Use the 60 free seconds per week first. |
| Napster Omniagent | Covered by the $250 entry credits; track minutes per turn and report the total in the stage report. |
| Sign-Speak key test | $0 — free sign-up and trial only. |

A turn whose relayed text would sign to more than 30 seconds of video is 422
`validation_failed` at creation: the agent's prompt (§6) already keeps relayed
messages short, and this cap stops a runaway message from spending the budget.

## 11. Acceptance checks

The reviewer runs these against the stage folder. There is no shipped harness for
this track, so these checks are the stage's tests. All of them must pass.

1. `docker build` succeeds from a clean checkout and `RUN.md` starts the service
   with no manual setup; `GET /health` returns 200 within 60 seconds.
2. The scripted turn in Appendix A completes: the turn reaches `ready`, the relayed text is the hearing person's words relayed word for word, and the sign video plays on the demo page.
3. The sign video is vendor-generated for that exact relayed text: the reviewer
   checks the service's log for the turn (Signapse request text, video reference,
   billed seconds) and confirms the request text equals the turn's `relay_text`.
4. A second turn with different text produces a different video. (A service that
   serves one canned video for every turn fails this check.)
5. `KEY_TEST.md` exists in the stage folder, in the format of §8, with a verdict
   recorded. `minutes_spent` is 30 or less.
6. No API key, token, or credential appears anywhere in the repository, in the
   service's logs, in a response body, or in client-side code. The reviewer searches
   the repo for `NAPSTER_API_KEY`, `SIGNAPSE_API_KEY`, `SIGN_SPEAK_API_KEY`, and
   `sk-` before accepting.
7. Total Signapse spend for the stage's checks is within the §10 cap, as shown by
   the turns' `cost` records.
8. A vendor failure does not take the service down: with the vendor unreachable
   (key removed or endpoint blocked), a turn is recorded `failed` and `/health`
   still returns 200.
9. The demo page at `GET /` shows a turn's input, relayed text, a "signing…" state
   while the video generates, and the video when ready — with no API key in the
   page source.

## Appendix A. Demo turn script (the Stage 1 check turn)

One turn, typed input, used for check 2:

1. Hearing person (typed, a message for the Deaf person, Maya): "Hi Maya, are you free for lunch on Saturday?"
2. Agent relays the message by voice and text. The exact wording is the hearing person's; the check is
   that the agent relays it word for word, in one or two short sentences.
3. Signapse signs the relayed message (about 15 seconds — the demo page shows "signing…",
   and does not pretend it is instant).
4. The sign video plays on the demo page next to the relayed text.

This script is also the first turn of the Stage 3 demo video; the full ~3-minute
demo script is defined in the Stage 3 spec.

## Appendix B. What Stage 1 does not decide

- Whether Stage 2 is built: decided by §8, not by preference.
- The conversation UI beyond the minimal page in §3.4: Stage 3.
- The submission (video, repository link, 500-word summary): Stage 4. The Napster
  submission is due Mon Nov 30, 2026, 11:59 PM PT — confirm the time of day on the
  Napster page at submission.
