# SignBridge — Stage 2: the sign-to-text leg

The Stage 1 requirements continue to apply, with the additions below. This stage
applies ONLY if the Stage 1 §8 key test recorded verdict: pass in `KEY_TEST.md`.
If it recorded fail, do not build this stage at all. Stage 3 proceeds from the
Stage 1 §9 fallback instead. The implementer reads `KEY_TEST.md` before writing
any code, and the reviewer checks it first — a Stage 2 built on a fail verdict
fails review.

This stage adds the second half of the conversation: the Deaf person signs a reply
on camera, Sign-Speak returns the text of what was signed, that text becomes the
next turn's input, the Napster Omniagent answers, and Signapse signs the answer.
A full exchange is now hearing turn (Stage 1) → signed turn (this stage) →
signed reply.

Build from the supplied requirements. Vendor documentation is the authority for that
vendor's wire format (endpoints, headers, request shapes); this specification is the
authority for this service's behaviour. Do not invent a vendor endpoint. Where this
spec names a vendor behaviour, read the vendor's docs at build time and follow them.

Hosted only. No local models anywhere in this service.

## 1. Scope

One signed turn works like this: the service receives a short ASL clip; Sign-Speak
returns the text of what was signed; that text is the turn's input, used exactly as
returned — no editing, no "cleaning up" the recognition; the Napster Omniagent
replies; Signapse signs the reply; the service serves the clip, the recognized text,
the reply text, the voice reply, and the sign video together.

The following apply to all operations (in addition to Stage 1 §1):

1. The recognized text is the vendor's text, unedited. The service never rewrites,
   shortens, or paraphrases a recognition before it becomes a turn's input.
2. The service never claims recognition is live or instant. A signed turn shows a
   "recognizing…" state while Sign-Speak works, and the clip and the recognized
   text are shown side by side so a viewer can judge whether the recognition was
   right.
3. The service never presents a signed turn as a certified interpretation.
   Recognition is AI-generated with no human check; the turn is presented as a
   translation aid.
4. No API key, token, or credential ever appears in client-side code, in the
   repository, in logs the service writes, or in a response body. (Stage 1 §1.3
   continues to apply, and now covers `SIGN_SPEAK_API_KEY` as well.)
5. The service makes no provider call for a read. Only a turn makes provider calls.

Out of scope for this stage: the polished conversation UI (Stage 3), and submission
artefacts (Stage 4). The Stage 1 text turn is unchanged.

## 2. Delivery and deployment

Copy the stage-1 folder forward and extend the copy. Do not change the stage-1
folder. Deliver the same HTTP service, `Dockerfile`, and `RUN.md`, extended for
this stage. The `Dockerfile` still builds and starts with no manual setup, still
runs on its own with `-e PORT=<port>` and a port mapping, and still has all runtime
dependencies inside the single container.

### Vendor access

| Vendor | Used for | Key |
|---|---|---|
| Sign-Speak API | Sign-to-English recognition (this stage) | `SIGN_SPEAK_API_KEY`, obtained in the Stage 1 §8 key test. Server side only, never in client code. |
| Napster API | The Omniagent (Stage 1 §6, unchanged) | `NAPSTER_API_KEY` |
| Signapse SignStream | Text to sign-language video (Stage 1 §7, unchanged) | `SIGNAPSE_API_KEY` |

Sign-Speak's API docs are at https://app.theneo.io/sign-speak/sign-speak-api —
REST and WebSockets, billed per second of input after a trial period. Confirm the
exact key name, header, and request shape from the docs at build time; the docs are
the authority. The real-time ASL-to-voice tool is pilot-gated; the Stage 1 key test
established that this account's key works for recognition — this stage uses exactly
the access the test verified, and no other Sign-Speak tool.

### Resource limits

Stage 1 §2 limits continue to apply, with one addition: a signed clip is at most
30 seconds and 25 MB. A clip over either limit is 422 `validation_failed` at
creation.

## 3. Runtime contract

### 3.1 Listening and health

Stage 1 §3.1 and §3.2 continue to apply unchanged. `/health` still makes no
provider call.

### 3.2 Turns

`POST /turns` is extended. A turn is created either with text (Stage 1) or with a
signed clip (this stage), never both:

```http
POST /turns
Content-Type: application/json

{ "signed_clip_b64": "<base64 video, mp4 or webm, at most 30 s and 25 MB>" }

->  202
{
  "turn_id": "t_2",
  "state": "recognizing",
  "input": null,
  "input_source": "signed",
  "reply_text": null,
  "signed": { "status": "recognizing", "clip_url": "/turns/t_2/clip.mp4", "recognized_text": null },
  "sign": { "status": "not_started", "video_url": null },
  "cost": { "napster_minutes": 0, "signapse_seconds": 0, "sign_speak_seconds": 0 }
}
```

- Creating a signed turn starts recognition at once and returns at once. The caller
  polls the turn. The recognized text appears first and becomes the turn's `input`;
  the agent's reply text follows; the sign video follows once Signapse has
  generated it.
- `input_source` is `"text"`, `"voice"`, or `"signed"`. A Stage 1 text turn carries
  `"text"` (or `"voice"` where the Napster session provides it) and `signed: null`.
- `state` gains `recognizing`: a signed turn is `recognizing` while Sign-Speak has
  not returned text, then `answering`, then `signing`, then `ready` or `failed`
  (Stage 1 §3.3 states continue to apply).
- `signed.status` is `recognizing`, `ready`, or `failed`, independently of the turn
  state.
- `signed.clip_url` is a URL this service serves. The bytes it serves are the clip
  the turn was created from, stored by the service. The service never redirects a
  client to a vendor URL.
- `signed.recognized_text` is the vendor's text, exactly as returned. It is null
  until recognition completes, and it equals the turn's `input` once it does.
- A turn created with both `input` and `signed_clip_b64` is 422
  `validation_failed`. A turn created with neither is 422. A clip that is empty,
  unparseable as video, longer than 30 seconds, or larger than 25 MB is 422.
- `GET /turns/{turn_id}` for an unknown id is 404 `not_found` (unchanged).

### 3.3 Demo page

Stage 1 §3.4 continues to apply, extended: the page shows a signed turn's clip
playing, the recognized text next to it, a "recognizing…" state while recognition
runs, and the agent's signed reply when ready. It contains no API key and makes no
vendor call directly.

### 3.4 Conventions

Stage 1 §3.5 continues to apply.

## 4. Model

### Turns

Stage 1 §4 continues to apply, with the turn shape extended as in §3.2:
`input_source`, `signed` (null for text turns), and `cost.sign_speak_seconds`.
Turns are listed newest first; `GET /turns?limit=50&offset=0` is unchanged.

### Cost

`cost.sign_speak_seconds` is the seconds of clip input Sign-Speak billed for this
turn, as reported by the vendor or measured by the service from the clip's
duration. It is 0 while the trial covers the usage or until the vendor reports it.
The service keeps a running total per turn and never charges a turn for another
turn's usage. `cost.napster_minutes` and `cost.signapse_seconds` are unchanged
from Stage 1 §4.

## 5. Errors

Stage 1 §5 continues to apply, with these additions:

| Status | `code` | When |
|---|---|---|
| 422 | `validation_failed` | Both `input` and `signed_clip_b64` present, or neither; clip empty, unparseable, over 30 s, or over 25 MB |
| 502 | `provider_unavailable` | Sign-Speak failed after one retry, or returned no text for a clip; the vendor is named in `message` |

A recognition failure never becomes a 500 and never loses the turn: the turn is
recorded with `state: "failed"` and `signed.status: "failed"` (or the sign leg
left at the status it reached), and the service stays up and serving. A vendor
that answers with an error costs nothing to retry once; a second failure is the
failure recorded for the turn.

## 6. The Sign-Speak leg

The clip of a signed turn is sent to the Sign-Speak API, which returns the text of
what was signed. The request follows the vendor's docs (REST or WebSocket as the
docs provide); the service never blocks a turn-creation response on recognition.

- Recognition starts only after the turn is created and the clip is stored.
- The returned text becomes the turn's `input` exactly as returned. If the vendor
  returns a confidence score or alternative readings, the service records them in
  its own log for the turn; it does not invent a confidence value, and it does not
  show one the vendor did not return.
- A recognition that fails is retried once. A second failure marks the signed leg
  `failed` and the turn `failed` (§5). A recognition that returns no text is a
  failure the same way (§5).
- The service keeps the vendor's response for the turn (clip reference, returned
  text, billed seconds) in its own log, so the reviewer can check that the turn's
  `input` equals the vendor's text.

Do not quote Sign-Speak's vendor accuracy claims (BLEU 55.1 / 60, or any similar
figure) anywhere in this service, its docs, or the submission. They are unverified,
with no published method.

## 7. The agent and signing legs

Unchanged from Stage 1 §6 and §7, except the turn's input now comes from
recognition: the agent answers the recognized text under the same system prompt
(plain short sentences, ≤40 words), and Signapse signs the reply text exactly as
the agent wrote it. The sign request still starts only after `reply_text` is
final, and the video is still stored and served by the service.

## 8. Cost budget

| Item | Cap for this stage's checks |
|---|---|
| Sign-Speak API | $0 if the trial covers this stage's checks; otherwise $5 total. Record per-turn `sign_speak_seconds` either way. |
| Signapse SignStream | $5 total for this stage's checks. Use the 60 free seconds per week first. |
| Napster Omniagent | Covered by the $250 entry credits; track minutes per turn and report the total in the stage report. |

The Stage 1 §10 cap still applies to a turn whose reply would sign to more than
30 seconds of video: 422 `validation_failed` at creation.

## 9. Acceptance checks

The reviewer runs these against the stage folder, in addition to the Stage 1 checks
that still apply. All of them must pass.

1. `KEY_TEST.md` in stage-1 records verdict: pass. A stage built on a fail verdict
   fails review outright.
2. `docker build` succeeds from a clean checkout and `RUN.md` starts the service
   with no manual setup; `GET /health` returns 200 within 60 seconds.
3. The scripted turn in Appendix A completes: the clip's signing is recognized as
   the sentence signed, the agent answers in one or two short sentences, and the
   sign video plays on the demo page.
4. The recognized text is the vendor's text, unedited: the reviewer checks the
   service's log for the turn (Sign-Speak response, clip reference, billed
   seconds) and confirms the response text equals the turn's `input` and
   `signed.recognized_text`.
5. A second signed turn with a different clip produces a different recognized
   text. (A service that returns one canned text for every clip fails this check.)
6. A clip the vendor cannot read (no signing in frame, or an empty clip) is
   recorded `failed` with 502 naming Sign-Speak, and `/health` still returns 200.
7. No API key, token, or credential appears anywhere in the repository, in the
   service's logs, in a response body, or in client-side code. The reviewer
   searches the repo for `NAPSTER_API_KEY`, `SIGNAPSE_API_KEY`,
   `SIGN_SPEAK_API_KEY`, and `sk-` before accepting.
8. Total spend for the stage's checks is within the §8 caps, as shown by the
   turns' `cost` records.
9. The demo page at `GET /` shows a signed turn's clip playing, the recognized
   text next to it, a "recognizing…" state while recognition runs, and the agent's
   signed reply when ready — with no API key in the page source, and no claim
   that recognition is live, instant, or certified.
10. A Stage 1 text turn still completes unchanged (the Appendix A turn from
    Stage 1).

## Appendix A. Demo turn script (the Stage 2 check turn)

Two turns, in order. The first is the Stage 1 check turn; the second is the new
leg:

1. Hearing person (typed): "Hi, I'm looking for the library — can you help?"
2. Agent answers by voice and text; Signapse signs the answer.
3. Deaf person (signed clip, one simple sentence, well lit, hands and face in
   frame): "Thank you! Is there a children's section?"
4. The service recognizes the clip; the recognized text is shown next to the clip.
5. Agent answers by voice and text (one or two short sentences); Signapse signs
   the answer (about 15 seconds — the demo page shows "signing…" and does not
   pretend it is instant).
6. The sign video plays on the demo page next to the reply text.

This script is the second exchange of the Stage 3 demo video; the full ~3-minute
demo script is defined in the Stage 3 spec.

## Appendix B. What Stage 2 does not decide

- Whether Stage 2 is built at all: decided by `KEY_TEST.md`, not by preference.
  If the verdict is fail, this spec is not built, and Stage 3 builds on the
  Stage 1 §9 fallback.
- The conversation UI beyond the page in §3.3: Stage 3.
- The submission (video, repository link, 500-word summary): Stage 4.
