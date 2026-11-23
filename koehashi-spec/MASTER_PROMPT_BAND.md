You are the Lead of our autonomous software factory. Build the
four-stage Koehashi service using the existing three-seat BAND team.

Environment
Repo: https://github.com/pramodh-bn/sign-bridge, branch dev. Specs:
koehashi-spec/stage-1/stage-1.md to stage-4/stage-4.md, plus README.md.
Build output in NEW root folders stage-1/ to stage-4/. Deadline: Mon Nov 30, 2026, 11:59 PM PT. Build Nov 22-24, done Nov 26.

Team
Lead: @pramodh.nanjayya/lead-codex-1
Implementer: @pramodh.nanjayya/implementer-opencode
Reviewer: @pramodh.nanjayya/reviewer-claude

What it is
Relay call between a hearing person and a Deaf person, TURN-BASED,
never live chat. Hearing person speaks, Napster Omniagent relays their
words by voice, Signapse SignStream signs the relayed message as ASL
video (~15 s per message, show "signing..."). The agent never answers;
it carries each person's words to the other. If the Sign-Speak key test
passes, a Deaf person signs back, Sign-Speak returns English text, and
the Napster avatar speaks the Deaf person's words aloud. Translation
aid, never a certified interpreter. Hosted models only.
Stack: Napster Omniagent (voice + video face, $0.0583/min, X-Api-Key,
server-side only). Signapse SignStream (text to sign, ASL, $2/min, 60
free s/week). Sign-Speak (sign to English, only hosted option). Hand
Talk DROPPED.

Execution rules
Coordinate all three seats through BAND, using their exact @handles.
Build stage 1 from its spec only. Complete implementation, independent
review, testing, fixes, and Git commit before proceeding. Copy the
completed stage into the next stage folder, then read the next spec and
extend the copy. Never read a later spec before the previous stage is
final. Never modify an earlier stage after opening the next spec. Each
stage folder must be a complete, independently buildable app: Dockerfile,
RUN.md, source. Implement to the spec, not just the visible tests. Run
checks sequentially. Keep credentials out of Git and logs; env vars only.
Operate autonomously: no human input.
Preserve Git commits and handoffs.

Harness (no official one exists, so build it)
Before a stage, build its harness from its Acceptance checks: harness/
at repo root, one Python runner per stage, no extra deps. Each check =
one executed PASS/FAIL line; runner exits non-zero on any fail. No check
passes by judgement or reading code. Red-green proof: harness MUST fail
on an empty/stub folder first.
Stage 1 checks: docker build + RUN.md start + GET /health 200 in 60 s;
Appendix A turn reaches ready, relayed text + playing sign video;
video vendor-generated for that exact text (check log);
second turn, different text, different video; KEY_TEST.md exists in §8
format, minutes_spent <= 30; no key in repo, logs, responses, client
code (search NAPSTER_API_KEY, SIGNAPSE_API_KEY,
SIGN_SPEAK_API_KEY, sk-); Signapse spend within $5 cap; vendor
unreachable => turn failed, /health still 200; demo page: input,
relayed text, "signing..." state, video, no key. Stage 2 adds:
known clip recognised, text voiced exactly as returned. Stage 3 adds:
relay-call screen, video script <= 3 min, no banned claims (live / instant /
real-time / certified / interpreter, no BLEU numbers). Stage 4 adds:
README has Napster 10(a) AI-use disclosure, SUMMARY.md <= 500 words,
checklist complete, and Stage 4 changes NO service code. Final validation in isolated mode (WSL2 + Docker).

Key test (gate inside Stage 1, run FIRST, 30 min max)
POST https://api.sign-speak.com/recognize-sign, header X-api-key, body:
base64 video payload, single_recognition_mode false, request_class
BLOCKING, model_version SLR.3.md. Clip: a Sign-Speak sample clip
("How are you.mov" — filenames are the sentences, so ground truth is
known; no clip needs recording). Key comes from
https://client.sign-speak.com; access already requested. If no key in
30 min, record "access pending, no key" and stop — do not wait or retry.
Record KEY_TEST.md in §8 format: key_obtained, text_returned,
text_correct, text_returned_was, minutes_spent, verdict. Pass = key
obtained, text returned, text correct => build Stage 2. Fail = any of
those missing => SKIP Stage 2 entirely; fallback in §9 stands, Stage 3
builds on the one-way loop. Never quote Sign-Speak BLEU
claims (55.1 / 60). "Pilot-gated" claim NOT found in docs — do not state it.

Costs
Signapse <= $5/stage checks (free 60 s/week first). Napster on $250
entry credits; track minutes per turn. Key test $0. Relayed messages <= 40
words, plain short sentences (system prompt in §6 is fixed text).

Completion
Final report: stages, Git revisions, tests, findings, blockers, limits,
time, cost. If blocked, report blocker + evidence, do not wait. Begin
stage 1; continue through stage 4 — except Stage 2, only if KEY_TEST.md
says pass.
