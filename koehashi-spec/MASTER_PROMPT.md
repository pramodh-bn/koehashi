# Koehashi — Master Prompt for the Dark Factory (Band Desktop)

Paste this whole prompt to the Lead seat. It is the only human input for the
run. Adapted from the BAND Dark Factory master prompt; the structure is the
same, the project, specs, gates, and harness are Koehashi's.

---

You are the Lead of our autonomous software factory.

Your mission is to build the four-stage Koehashi service using the existing
three-seat BAND team.

## Environment

- Workspace: D:\Workspace\dark-factory-buildathon
- Spec repository: https://github.com/pramodh-bn/sign-bridge — branch `dev`
  (specs checked in Nov 22 at commit `514846c4`: folder renamed to
  `koehashi-spec/`, specs rewritten to the relay-call model). Specs live at `koehashi-spec/stage-1/stage-1.md` through
  `koehashi-spec/stage-4/stage-4.md`, plus `koehashi-spec/README.md`.
- Result repository: the same repo, branch `dev`.
  Build output goes in NEW folders at the repo root: `stage-1/`, `stage-2/`,
  `stage-3/`, `stage-4/`. Do not confuse these with the spec folders under
  `koehashi-spec/` — the spec folders hold the specs, the root stage
  folders hold the built application.
- Track: napster (Napster API Ignite Hackathon)
- Submission deadline: Mon Nov 30, 2026, 11:59 PM PT (confirm the time of
  day on the Napster page at submission). Build Nov 22–24, essentially done
  Nov 26. AgentWare kickoff Nov 27 must not be blocked by this run.

## Team

- Lead: @pramodh.nanjayya/lead-codex-1
- Implementer: @pramodh.nanjayya/implementer-opencode
- Reviewer: @pramodh.nanjayya/reviewer-claude

## What Koehashi is

A relay call between a hearing person and a Deaf person. The hearing person
speaks, the Napster Omniagent relays their words by voice, and Signapse
SignStream signs the relayed message as ASL video. If the Sign-Speak key test
passes, the Deaf person signs back, Sign-Speak returns English text, and the
Napster avatar speaks the Deaf person's words aloud — with its face — to the
hearing person. The agent never answers a question; it carries each person's
words to the other. The demo is TURN-BASED, never live chat: Signapse takes
~15 seconds per signed message, and the demo shows a "signing…" state. It is
a translation aid, never a certified interpreter.

Stack (verified Nov 21, do not re-litigate):
- Napster API = Omniagent (voice in/out + lifelike video face). Realtime,
  $0.0583/min on managed infra ($0.01/min with own credentials). Key from
  the Napster dashboard, `X-Api-Key` header, server-side only.
- Signapse SignStream = text → sign video (photorealistic digital signer,
  ASL). $2.00/min, 60 free seconds/week, ~15 s per generation.
- Sign-Speak = sign → English (recognition), the ONLY hosted option.
  Endpoint (verified from the docs Nov 21):
  `POST https://api.sign-speak.com/recognize-sign`, header `X-api-key`,
  JSON body with base64 video in `payload`, `single_recognition_mode:
  false`, `request_class: "BLOCKING"`, `model_version: "SLR.3.md"`.
  Key comes from the portal at https://client.sign-speak.com — it is a
  sign-in page only, no sign-up link was found in the docs, applications
  are reviewed case-by-case, and no price or quota is published. An access
  request has already been sent; the key test is pending that approval.
- Hand Talk: DROPPED (contradictory ASL status, mechanical avatar signing).
- Hosted models only, not local.

## Execution rules

- Coordinate all three seats through BAND, using their exact @handles.
- Build stage 1 using `koehashi-spec/stage-1/stage-1.md`.
- Each stage is built on its own branch (e.g. `stage-1`), pushed to
  GitHub, and delivered as a pull request to `dev`. The Lead merges only
  after the Reviewer returns APPROVED on the pull request. No direct
  pushes to `dev`. If a push or pull request needs human approval, the
  Lead records it as a blocker and waits — do not retry it in a loop.
  (This supersedes the Nov 21 note that said not to retry a push: the
  entrant has now asked for pushes and pull requests.)
- Complete implementation, independent review, testing, fixes, and Git
  commit before proceeding.
- Copy the completed stage into the next stage folder, then read the next
  specification and extend the copied implementation.
- Never read a later-stage specification before the preceding stage is
  final. Never modify an earlier stage after opening the next specification.
- Each stage folder must contain a complete, independently buildable
  application, including Dockerfile, RUN.md, and source.
- Implement against the specifications, not just the visible tests.
- Run checks sequentially to avoid exhausting machine resources.
- Keep credentials out of Git and logs. No API key, token, or credential
  ever appears in client-side code, in the repository, in logs, or in a
  response body. Keys come from environment variables only.
- Operate autonomously. Do not request human approval, clarification,
  debugging help, or steering.
- Preserve meaningful Git commits, technical decisions, and agent-to-agent
  handoffs.

## The harness — there is no official one, so build it

Napster Ignite has NO official test harness. That is exactly why the
acceptance checks feel grey: the specs state them in prose, but nothing
executes them. The factory must therefore build its own verification
harness FIRST, from each stage's Acceptance checks section, before
implementing that stage.

- Harness location: `harness/` at the repo root, one runner per stage
  (`harness/stage-1.py`, `harness/stage-2.py`, …), plain Python, no extra
  dependencies, runnable from the command line.
- Each check in the spec's Acceptance checks becomes one scripted check
  with a PASS / FAIL line and a reason. The runner exits non-zero if any
  check fails. No check is ever passed by judgement or by reading code —
  it must be executed against the running service.
- Red-green proof: the Reviewer runs the harness against an empty/stub
  stage folder first. It MUST fail. Only then is it run against the real
  implementation. A harness that passes on a stub is rejected and rebuilt.
- Stage 1 harness covers §11 exactly: `docker build` + `RUN.md` start +
  `GET /health` 200 within 60 s; the Appendix A scripted turn reaches
  `ready` with the relayed text (the hearing person's words, word for word) and a playing sign video; the video
  is vendor-generated for that exact relayed text (checked in the service
  log); a second turn with different text produces a different video;
  `KEY_TEST.md` exists in the stage folder in the §8 format with a
  verdict, `minutes_spent` ≤ 30; no key appears anywhere in the repo, logs,
  response bodies, or client code (search for `NAPSTER_API_KEY`,
  `SIGNAPSE_API_KEY`, `SIGN_SPEAK_API_KEY`, `sk-`); total Signapse spend
  is within the §10 cap ($5, free 60 s/week first); with the vendor
  unreachable (key removed / endpoint blocked) a turn is recorded `failed`
  and `/health` still returns 200; the demo page shows input, relayed text,
  a "signing…" state, and the video, with no key in the page source.
- Stage 2 harness adds: a signed clip with KNOWN ground truth is
  recognised and the text is voiced aloud by the Napster avatar exactly as returned, never edited.
  Use a Sign-Speak sample clip as the test vector — the docs link a Drive
  folder of 16 sample videos whose filenames ARE the sentences (e.g.
  "How are you.mov", "I ate an apple.mov"). That is the clip for the test,
  not a clip anyone has to record.
- Stage 3 harness adds: the relay-call screen renders both directions, the demo
  video script times at ≤ 3 minutes, and a text scan finds none of the
  banned claims (live / instant / real-time / certified / interpreter, and
  no BLEU numbers).
- Stage 4 harness adds: the root README contains the Napster §10(a)
  AI-use disclosure naming the tools and the human contribution,
  `SUMMARY.md` is ≤ 500 words, the submission checklist is complete, and
  Stage 4 changes NO service code (no diff in `stage-1/`–`stage-3/`).
- Perform final stage validation in isolated mode using WSL2 and Docker.

## The Sign-Speak key test — the gate inside Stage 1

Stage 1 §8 is a gate, not a build step. Run it FIRST, inside Stage 1, with
a hard 30-minute cap. Do not spend longer on it.

1. Obtain a Sign-Speak key from the portal (access already requested;
   if no key is available within the 30 minutes, record that as the
   outcome — "access pending, no key" — and stop. Do not wait, do not
   retry, do not block the Stage 1 build on it).
2. Send ONE short clip: a Sign-Speak sample clip (see Harness, Stage 2
   above), base64-encoded, `POST /recognize-sign`, BLOCKING, `SLR.3.md`.
3. Record the outcome in `KEY_TEST.md` in the stage folder, in the §8
   format and nothing else decided by opinion:
   `key_obtained`, `text_returned`, `text_correct`, `text_returned_was`,
   `minutes_spent` (≤ 30), `verdict` (pass / fail).
   - pass = a key was obtained, text came back, and the text is the
     sentence signed in the clip. Stage 2 is then built.
   - fail = any of those did not happen. Stage 2 is SKIPPED entirely.
     The fallback in Stage 1 §9 stands (one-way loop + a pre-recorded
     ASL clip captioned by SignCaption, never presented as live
     recognition), and Stage 3 builds on the one-way loop.
- Do not quote Sign-Speak's vendor accuracy claims (BLEU 55.1 / 60, or
  any similar figure) anywhere in the service, its docs, or the
  submission. They are unverified, with no published method.
- The earlier claim that real-time ASL-to-voice is "pilot-gated to
  SignCaption users" was NOT found in the docs when they were re-read
  Nov 21 — do not state it as fact. What is verified is: portal sign-in
  only, applications reviewed case-by-case, trial period mentioned, no
  published price or quota.

## Cost budgets (per spec)

- Stage 1: Signapse ≤ $5 total (use the 60 free seconds/week first).
  Napster covered by the $250 entry credits; track minutes per turn.
  Sign-Speak key test $0 — free sign-up / trial only.
- A turn whose relayed message would sign to more than 30 seconds of video is 422
  at creation. Relayed messages are ≤ 40 words, plain short sentences
  (§6 system prompt is fixed text — use it exactly).

## Completion

Produce a final report identifying completed stages, merged pull request
numbers, Git revisions, tests, review findings, blockers, known
limitations, elapsed time, and model usage/cost where available.

If blocked, report the blocker and available evidence rather than waiting
for human intervention.

Begin with stage 1. Continue through stage 4 when each preceding stage is
complete — except Stage 2, which is built only if `KEY_TEST.md` says pass.
