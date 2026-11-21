# SignBridge — Stage 3: demo packaging

The Stage 1 and Stage 2 requirements continue to apply, with the additions below.
This stage packages the built loop into the thing a judge watches: the
conversation UI and the ~3-minute demo video. Two branches, decided by
`KEY_TEST.md` in stage-1 — not by preference:

- **Two-way branch** (`KEY_TEST.md` verdict: pass; Stage 2 built): the UI and the
  video show the full two-way conversation — hearing turn, signed turn, signed
  reply.
- **Fallback branch** (verdict: fail; Stage 2 skipped): the UI and the video show
  the Stage 1 one-way loop plus the Stage 1 §9 fallback — a pre-recorded ASL clip
  captioned by SignCaption. The demo never presents the captioned clip as live
  recognition.

Build from the supplied requirements. Vendor documentation is the authority for that
vendor's wire format; this specification is the authority for this service's
behaviour and for what the demo may claim.

Hosted only. No local models anywhere in this service.

## 1. Scope

This stage delivers two things:

1. **The conversation UI** — a polished two-pane page replacing the minimal
   Stage 1 page, showing a whole conversation in order: hearing turns and signed
   turns (two-way branch) or hearing turns plus the labelled captioned clip
   (fallback branch).
2. **The demo video script and the recorded demo run** — the exact turns, in
   order, that the video films, so the video is reproducible from the service and
   every beat in it is a real turn.

The following apply to everything this stage produces:

1. The demo never claims signing is live or instant. Every generating step shows
   an honest state: "recognizing…", "answering…", "signing… about 15 seconds".
2. The demo never presents signing as a certified interpretation. Signing is
   AI-generated with no human check; the UI and the video present it as a
   translation aid.
3. The demo never presents a captioned clip as live recognition (fallback branch).
   The clip is labelled as pre-recorded and captioned, in the UI and in the video.
4. The demo never quotes Sign-Speak's vendor accuracy claims (BLEU 55.1 / 60, or
   any similar figure).
5. No API key, token, or credential ever appears in client-side code, in the
   repository, in logs the service writes, or in a response body, or in the video.

Out of scope for this stage: submission artefacts (Stage 4). The service behaviour
itself is unchanged except for the UI in §3.

## 2. Delivery and deployment

Copy the previous stage folder forward and extend the copy. Do not change any
earlier stage folder. Deliver the same HTTP service, `Dockerfile`, and `RUN.md`,
with the UI in §3. The `Dockerfile` still builds and starts with no manual setup,
still runs on its own with `-e PORT=<port>` and a port mapping, and still has all
runtime dependencies inside the single container.

### Resource limits

Stage 1 §2 limits continue to apply. The video's signing is budgeted in §6: the
filmed video uses at most 60 seconds of signed output.

## 3. Runtime contract

### 3.1 Listening and health

Stage 1 §3.1 and §3.2 continue to apply unchanged.

### 3.2 Turns

Stage 1 §3.3 and Stage 2 §3.2 (where built) continue to apply unchanged. This
stage adds no endpoint.

### 3.3 Conversation UI

```http
GET /  ->  200, HTML
```

This page replaces the minimal Stage 1 page. It shows a conversation, not a
single turn:

- **Two panes.** "Hearing" — type a message (voice input where the Napster
  session provides it); the agent's reply text and voice appear here. "Signing" —
  the sign video for each reply plays here; in the two-way branch, a "sign a
  reply" control records a short clip (at most 30 seconds, in the browser, or a
  clip file upload where the browser has no camera) and sends it as a signed
  turn; in the fallback branch there is no "sign a reply" control.
- **Turn history, in order, newest last.** Each turn shows its input (and the
  clip, where signed), the recognized text next to its clip, the reply text, and
  the sign video — with the honest state while anything generates
  ("recognizing…", "answering…", "signing… about 15 seconds").
- **Fallback branch, captioned clip block.** The pre-recorded ASL clip plays in
  its own block, labelled in the UI: "Pre-recorded ASL clip — captioned by
  SignCaption. Shown to demonstrate the sign-to-text direction; this is not live
  recognition." The caption text is shown under the clip.
- **Copy rules.** The page contains no claim that signing or recognition is live,
  instant, real-time, or certified, and no vendor accuracy figure. The one
  permitted use of the word "live" is the fallback label's own negation ("this is
  not live recognition"). Signing is labelled where it appears as "AI-generated
  translation aid".
- The page contains no API key and makes no vendor call directly; every vendor
  call goes through this service.

### 3.4 Conventions

Stage 1 §3.5 continues to apply.

## 4. Model

Stage 1 §4 and Stage 2 §4 (where built) continue to apply unchanged. This stage
adds no model field.

## 5. Errors

Stage 1 §5 and Stage 2 §5 (where built) continue to apply unchanged. A UI failure
never becomes a vendor call: the page renders from the service's own turn records.

## 6. The demo video script

The video is at most 3 minutes, filmed against this service, with every beat a
real turn. The script below is the video's shot list; the exact input text for
every turn is given, so the filmed run is reproducible.

| Beat | Time | What happens | Service turn |
|---|---|---|---|
| 0 — Title | 0:00–0:15 | Title card: "SignBridge — two-way sign-language translation". One line underneath: "Eradicating the communication barrier for 70 million Deaf people." | — |
| 1 — Hearing turn | 0:15–1:00 | Hearing person (voice): "Hi, I'm looking for the library — can you help?" Agent answers by voice and text. "signing… about 15 seconds" shows; the sign video plays next to the reply. | Stage 1 Appendix A turn |
| 2 — Signed turn (two-way branch) | 1:00–2:00 | Deaf person signs: "Thank you! Is there a children's section?" "recognizing…" shows; the recognized text appears next to the clip. Agent answers; "signing…" shows; the sign video plays. | Stage 2 Appendix A turn |
| 2 — Captioned clip (fallback branch) | 1:00–2:00 | The pre-recorded ASL clip plays with its on-screen label ("Pre-recorded clip — captioned by SignCaption, not live recognition"). The caption text is shown; the agent answers the captioned text and the sign video plays. | Stage 1 §9 fallback clip |
| 3 — Second exchange | 2:00–2:45 | One more short exchange in the same loop (a follow-up question, one or two short sentences each way), showing the loop sustains beyond a single exchange. | One further turn of the same kind as Beat 1 or 2 |
| 4 — Close | 2:45–3:00 | Close on the mission line and the honest limits, on screen: "Turn-based by design — about 15 seconds per signed reply. Signing is AI-generated, with no human check." | — |

Rules for the filmed video:

- Total runtime is at most 3:00. The reviewer checks the video file's duration.
- The video's signed output is at most 60 seconds of Signapse video. Signapse
  spend for the video's takes is at most $5 total, using the 60 free seconds per
  week first.
- Every turn in the video is a turn on the service, with a turn record (input,
  reply text, cost) the reviewer can check. No turn in the video is staged
  outside the service.
- The video shows the "signing…" and "recognizing…" states as they appear in the
  UI. It does not cut them out to pretend the loop is instant.

## 7. Cost budget

| Item | Cap for this stage's checks and the video's takes |
|---|---|
| Signapse SignStream | $5 total, including the video's takes. Use the 60 free seconds per week first. |
| Sign-Speak API | $0 if the trial covers this stage's checks; otherwise $5 total. |
| Napster Omniagent | Covered by the $250 entry credits; track minutes per turn and report the total in the stage report. |

## 8. Acceptance checks

The reviewer runs these against the stage folder, in addition to the Stage 1 and
Stage 2 checks that still apply. All of them must pass.

1. `docker build` succeeds from a clean checkout and `RUN.md` starts the service
   with no manual setup; `GET /health` returns 200 within 60 seconds.
2. The full script in §6 runs on the service: every scripted turn completes
   `ready`, in order, on the branch this build took. The reviewer runs the
   script's turns and checks the turn records.
3. The UI at `GET /` shows a complete conversation in order — newest last — with
   each turn's input, reply text, and sign video, and the honest generating
   states. Two-way branch: a signed turn with its clip and recognized text is
   shown. Fallback branch: the captioned clip block with its label is shown, and
   there is no "sign a reply" control.
4. The UI copy check: the reviewer searches the page source for "live",
   "instant", "real-time", "certified", "interpreter", and "BLEU". None appears
   as a claim. The one permitted occurrence is the fallback label's own negation
   ("this is not live recognition").
5. The filmed video file is at most 3:00 long, and every beat in it matches a
   turn record on the service.
6. Signapse spend for the video's takes is within the §7 cap, as shown by the
   filmed turns' `cost` records.
7. No API key, token, or credential appears anywhere in the repository, in the
   service's logs, in a response body, in client-side code, or in the video. The
   reviewer searches the repo for `NAPSTER_API_KEY`, `SIGNAPSE_API_KEY`,
   `SIGN_SPEAK_API_KEY`, and `sk-` before accepting.
8. The Stage 1 acceptance checks still pass, and the Stage 2 checks still pass
   where Stage 2 was built (run the Stage 1 Appendix A turn and, where built,
   the Stage 2 Appendix A turn).

## Appendix A. The fallback clip (fallback branch only)

The pre-recorded ASL clip for the Stage 1 §9 fallback: one simple sentence, a few
seconds, well lit, hands and face in frame, recorded in advance. It is captioned
with Sign-Speak's SignCaption tool (upload the clip, receive captions). The caption
text is the text the agent answers in Beat 2. The clip is stored with the stage,
and the UI serves it from the service. The clip is never presented as a live
recognition, in the UI or in the video.

## Appendix B. What Stage 3 does not decide

- The submission artefacts (repo README, 500-word summary, submission checklist):
  Stage 4.
- The submission itself (on the Napster contest site, by the entrant): Stage 4.
