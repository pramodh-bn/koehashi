# Koehashi — Stage 2: the sign-to-text leg

The Stage 1 requirements continue to apply, with the additions below. This stage
applies ONLY if the Stage 1 §8 key test recorded verdict: pass in `KEY_TEST.md`.
If it recorded fail, do not build this stage at all. Stage 3 proceeds from the
Stage 1 §9 fallback instead. The implementer reads `KEY_TEST.md` before writing
any code, and the reviewer checks it first — a Stage 2 built on a fail verdict
fails review.

This stage adds the return half of the call: the Deaf person signs a message
on camera, Sign-Speak returns the text of what was signed, and the Napster
Omniagent speaks that text aloud — in its own voice, with its video face — so
the hearing person hears the Deaf person's words. The agent does not answer
the Deaf person; it speaks for them. A full exchange is now a hearing message
(Stage 1: spoken, then signed to the Deaf person) followed by a signed message
(this stage: signed, then voiced to the hearing person).

Build from the supplied requirements. Vendor documentation is the authority for that
vendor's wire format (endpoints, headers, request shapes); this specification is the
authority for this service's behaviour. Do not invent a vendor endpoint. Where this
spec names a vendor behaviour, read the vendor's docs at build time and follow them.

Hosted only. No local models anywhere in this service.

## 1. Scope

One signed turn works like this: the service receives a short ASL clip; Sign-Speak
returns the text of what was signed; the Napster Omniagent voices that text aloud
— speaking the Deaf person's words in its own voice, with its video face — for
the hearing person; the service serves the clip, the recognized text, and the
voiced text together. The sign leg does not run on a signed turn: there is
nothing to sign to the Deaf person in this direction, because the Deaf person
is the one who signed. The hearing person's next message is a new Stage 1 text
turn, which Signapse signs.

The following apply to all operations (in addition to Stage 1 §1):

1. The recognized text is the vendor's text, unedited. The service never rewrites,
   shortens, or paraphrases a recognition before the agent voices it.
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
| Napster API | The Omniagent (Stage 1 §6 relay prompt; in this stage it voices the recognized text aloud) | `NAPSTER_API_KEY` |
| Signapse SignStream | Text to sign-language video (Stage 1 §7, unchanged — runs on hearing turns only) | `SIGNAPSE_API_KEY` |

Sign-Speak's API docs are at https://app.theneo.io/sign-speak/sign-speak-api —
REST and WebSockets, billed per second of input after a trial period. Confirm the
exact key name, header, and request shape from the docs at build time; the docs are
the authority. The Stage 1 key test established that this account's key works for
recognition — this stage uses exactly the access the test verified, and no other
Sign-Speak tool.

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
  "voiced_text": null,
  "signed": { "status": "recognizing", "clip_url": "/turns/t_2/clip.mp4", "recognized_text": null },
  "sign": null,
  "cost": { "napster_minutes": 0, "signapse_seconds": 0, "sign_speak_seconds": 0 }
}
```

- Creating a signed turn starts recognition at once and returns at once. The caller
  polls the turn. The recognized text appears first; the Napster avatar then voices
  it aloud, and the turn is `ready` once it has been voiced.
- `input_source` is `"text"`, `"voice"`, or `"signed"`. A Stage 1 text turn carries
  `"text"` (or `"voice"` where the Napster session provides it), `voiced_text: null`,
  and `signed: null`.
- `state` gains `recognizing` and `voicing`: a signed turn is `recognizing` while Sign-Speak has
  not returned text, then `voicing` while the Napster avatar speaks it, then `ready` or `failed`
  (Stage 1 §3.3 states continue to apply).
- `signed.status` is `recognizing`, `ready`, or `failed`, independently of the turn
  state.
- `signed.clip_url` is a URL this service serves. The bytes it serves are the clip
  the turn was created from, stored by the service. The service never redirects a
  client to a vendor URL.
- `signed.recognized_text` is the vendor's text, exactly as returned. It is null
  until recognition completes.
- `voiced_text` is the text the Napster avatar speaks aloud. It equals
  `signed.recognized_text` exactly — the agent voices the Deaf person's words,
  word for word, adding nothing. It is null until recognition completes.
- `sign` is null on a signed turn: the sign leg runs on hearing turns only (§1).
- A turn created with both `input` and `signed_clip_b64` is 422
  `validation_failed`. A turn created with neither is 422. A clip that is empty,
  unparseable as video, longer than 30 seconds, or larger than 25 MB is 422.
- `GET /turns/{turn_id}` for an unknown id is 404 `not_found` (unchanged).

### 3.3 Demo page

Stage 1 §3.4 continues to apply, extended: the page shows a signed turn's clip
playing, the recognized text next to it, a "recognizing…" state while recognition
runs, and the Napster avatar voicing the recognized text when ready. It contains no API key and makes no
vendor call directly.

### 3.4 Conventions

Stage 1 §3.5 continues to apply.

## 4. Model

### Turns

Stage 1 §4 continues to apply, with the turn shape extended as in §3.2:
`input_source`, `signed` (null for text turns), `voiced_text` (null for text
turns), `sign` (null for signed turns), and `cost.sign_speak_seconds`.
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
- The returned text becomes the turn's `voiced_text` exactly as returned. If the vendor
  returns a confidence score or alternative readings, the service records them in
  its own log for the turn; it does not invent a confidence value, and it does not
  show one the vendor did not return.
- A recognition that fails is retried once. A second failure marks the signed leg
  `failed` and the turn `failed` (§5). A recognition that returns no text is a
  failure the same way (§5).
- The service keeps the vendor's response for the turn (clip reference, returned
  text, billed seconds) in its own log, so the reviewer can check that the turn's
  `voiced_text` equals the vendor's text.

Do not quote Sign-Speak's vendor accuracy claims (BLEU 55.1 / 60, or any similar
figure) anywhere in this service, its docs, or the submission. They are unverified,
with no published method.

## 7. The agent and signing legs

The Napster leg voices the recognized text: the Omniagent speaks it aloud in its
own voice, with its video face, word for word, adding nothing of its own. It does
not answer the Deaf person, explain, or summarize — it speaks for them, so the
hearing person hears their words. The relay system prompt (Stage 1 §6) still
governs how the agent speaks: plain short sentences, no idioms, no wordplay.

The Signapse leg does not run on a signed turn. There is nothing to sign to the
Deaf person in this direction — the Deaf person is the one who signed. The next
hearing message is a new Stage 1 text turn, and Signapse signs that message under
Stage 1 §7.

## 8. Cost budget

| Item | Cap for this stage's checks |
|---|---|
| Sign-Speak API | $0 if the trial covers this stage's checks; otherwise $5 total. Record per-turn `sign_speak_seconds` either way. |
| Signapse SignStream | $5 total for this stage's checks. Use the 60 free seconds per week first. |
| Napster Omniagent | Covered by the $250 entry credits; track minutes per turn and report the total in the stage report. |

The Stage 1 §10 cap still applies to a hearing turn whose relayed message would sign to more than
30 seconds of video: 422 `validation_failed` at creation.

## 9. Acceptance checks

The reviewer runs these against the stage folder, in addition to the Stage 1 checks
that still apply. All of them must pass.

1. `KEY_TEST.md` in stage-1 records verdict: pass. A stage built on a fail verdict
   fails review outright.
2. `docker build` succeeds from a clean checkout and `RUN.md` starts the service
   with no manual setup; `GET /health` returns 200 within 60 seconds.
3. The scripted turn in Appendix A completes: the clip's signing is recognized as
   the sentence signed, the Napster avatar speaks the recognized text aloud, and the clip and recognized text are shown side by side on the demo page.
4. The recognized text is the vendor's text, unedited: the reviewer checks the
   service's log for the turn (Sign-Speak response, clip reference, billed
   seconds) and confirms the response text equals the turn's `voiced_text` and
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
   text next to it, a "recognizing…" state while recognition runs, and the Napster avatar voicing the recognized text when ready — with no API key in the page source, and no claim
   that recognition is live, instant, or certified.
10. A Stage 1 text turn still completes unchanged (the Appendix A turn from
    Stage 1).

## Appendix A. Demo turn script (the Stage 2 check turn)

Two turns, in order. The first is the Stage 1 check turn; the second is the new
leg:

1. Hearing person (typed, a message for Maya): "Hi Maya, are you free for lunch on Saturday?"
2. Agent relays the message by voice and text; Signapse signs it.
3. Deaf person (Maya, signed clip, one simple sentence, well lit, hands and face in
   frame): "Yes! Saturday at 12 works for me."
4. The service recognizes the clip; the recognized text is shown next to the clip.
5. The Napster avatar speaks the recognized text aloud, in its voice with its face, so the hearing person hears Maya's words.
6. Hearing person replies with a new text turn ("Great — let's meet at the library entrance."), which the agent relays and Signapse signs (about 15 seconds — the demo page shows "signing…" and does not pretend it is instant).

This script is the second exchange of the Stage 3 demo video; the full ~3-minute
demo script is defined in the Stage 3 spec.

## Appendix B. What Stage 2 does not decide

- Whether Stage 2 is built at all: decided by `KEY_TEST.md`, not by preference.
  If the verdict is fail, this spec is not built, and Stage 3 builds on the
  Stage 1 §9 fallback.
- The conversation UI beyond the page in §3.3: Stage 3.
- The submission (video, repository link, 500-word summary): Stage 4.
