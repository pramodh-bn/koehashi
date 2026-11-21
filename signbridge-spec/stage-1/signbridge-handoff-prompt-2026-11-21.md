I'm continuing the SignBridge project from another thread. Here's the full state — please pick up from here without re-asking anything already decided.

PROJECT: SignBridge — a two-way sign-language translator agent, my entry for the Napster API Ignite hackathon. Submit Nov 30, 2026, 11:59 PM PT. Individuals only, one entry. Prizes $1k/$750/$500 + $250 Napster API credits per complete eligible entry. Judging: Use of Napster API 30%, technical execution 25%, creativity 25%, presentation 20%.

STACK (verified Nov 21, do not re-litigate):
- Napster API = the Omniagent (voice in/out + lifelike video face). Realtime architecture, $0.0583/min on managed infra ($0.01/min with own credentials). Key from Napster dashboard, X-Api-Key header, server-side only.
- Signapse SignStream = text → sign video (photorealistic digital signer, ASL). $2.00/min, 60 free seconds/week, ~15s per generation — the demo is TURN-BASED, not live chat. AI-generated, no human QA — frame as a translation aid, not a certified interpreter.
- Sign-Speak = sign → English (recognition), the ONLY hosted option. API docs: https://app.theneo.io/sign-speak/sign-speak-api. Real-time ASL-to-voice is pilot-gated to SignCaption users; whether a fresh free account gets a working recognition key is UNVERIFIED — this is the load-bearing unknown.
- Hand Talk: DROPPED (contradictory ASL status, mechanical avatar signing).
- Hosted models only, not local.

SPECS — ALL FOUR STAGES WRITTEN, local only:
~/workspace/goals/four-hackathon-sign-ups/files/signBridge-spec/ (stage-1.md through stage-4.md + README.md, 1,082 lines).
- Stage 1: one-way voice-to-sign loop (Napster Realtime + Signapse). §8 = the 30-min Sign-Speak key test recorded in KEY_TEST.md. §10 cost caps. Agent replies ≤40 words, plain short sentences.
- Stage 2: sign-to-text leg — ONLY if KEY_TEST.md verdict is pass. POST /turns extended with signed_clip_b64 (≤30s, ≤25MB); recognized text used EXACTLY as returned, never edited.
- Stage 3: demo packaging — two-pane conversation UI + full timed ~3-min video script. Two branches (two-way vs fallback) decided by KEY_TEST.md. No live/instant/real-time/certified/interpreter claims; no BLEU numbers.
- Stage 4: submission — changes NO service code. Root README (with Napster §10(a) AI-use disclosure naming the tools + my contribution), SUMMARY.md ≤500 words, submission checklist, SUBMISSION.md record. NOTE: rules say "five (5)" components but enumerate only four — re-check the contest page at submit time, never invent a fifth.

REPO: https://github.com/pramodh-bn/sign-bridge (private, hyphenated name). Stage 1 is pushed under lowercase signbridge-spec/. The push of stages 2–4 (camelCase signBridge-spec/, 5 files) timed out on approval twice — DO NOT retry the push unless I say so. After a confirmed push, the 2 lowercase files need deleting.

GATING NEXT STEP — THE SIGN-SPEAK KEY TEST (30 min, $0, free sign-up only):
1. Sign up free at the docs link above, obtain an API key (never paste the key in chat).
2. Send one short pre-recorded ASL clip: "Thank you! Is there a children's section?" — a few seconds, well lit, hands and face in frame.
3. Report: key_obtained, text_returned, text_correct, text_returned_was, minutes_spent, verdict (pass/fail).
Pass → build the full two-way demo (Stage 2, then Stage 3). Fail → stop chasing Sign-Speak; one-way voice-to-sign + a pre-recorded clip captioned by SignCaption is still a complete, submittable entry, and Stage 3 builds on that fallback.

BUILD METHOD: dark factory — I run the builds in Band Desktop, one stage at a time, in order, from the specs (reference pattern: https://github.com/band-ai/sf-buildathon-2026). Each stage's spec is the complete handoff; mandates must stay generic (naming the product in a mandate is disqualifying).

TIMELINE: key test today/tomorrow → build Nov 22–24 → essentially done Nov 26 → AgentWare kickoff Nov 27 → Napster submit Nov 30 (AgentWare freezes 1 PM ET the same day). Kiroween (Dec 4, PoseCraft) comes after Napster.

CONTEXT: ODSC × Nebius submitted Nov 20 ("Research Courtroom", live run). BAND Dark Factory is done/dropped, submission never confirmed — do not revive it. Napster rules §10: AI tools allowed with disclosure + meaningful human contribution (my contribution = architecture, vendor choices, specs, review, demo); disqualifier = submissions generated primarily through fully automated means without meaningful human contribution.

MY WORKING STYLE: brief, concrete answers. When I say I don't understand, drop to plain-language junior-level analogies immediately. No consequential action (purchases, applications, GitHub mutations) without my explicit approval. When I override a recommendation, stop debating and optimize the chosen path.
