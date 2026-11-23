# Koehashi-spec

Specifications for building Koehashi in the Dark Factory (Band Desktop), one
stage at a time. Modelled on the spec/stage pattern in
[band-ai/sf-buildathon-2026](https://github.com/band-ai/sf-buildathon-2026)
(`challenges/dossier/spec/stage-N.md`): each stage is a complete, precise,
testable spec, and each later stage extends the one before it instead of
replacing it.

## The stages

| Stage | Spec | What it builds | Status |
|---|---|---|---|
| 1 | `stage-1/stage-1.md` | One-way relay: hearing person's message relayed by the Napster Omniagent and signed by Signapse SignStream, plus the Sign-Speak key test as a recorded gate | **Ready — build this first** |
| 2 | `stage-2/stage-2.md` | The return leg: the Deaf person's signs recognized by Sign-Speak and voiced aloud by the Napster avatar — only if the Stage 1 key test passes; skipped otherwise | **Ready — build after Stage 1 is final; gated on KEY_TEST.md** |
| 3 | `stage-3/stage-3.md` | Demo packaging: the relay-call screen and the ~3-minute demo video script | **Ready — build after Stage 2 is decided** |
| 4 | `stage-4/stage-4.md` | Submission: repo README, 500-word summary, submission checklist, SUBMISSION.md | **Ready — build after Stage 3 is final** |

## The rules (from the BAND participant guide — they apply here too)

- **One stage at a time.** Build Stage 1 from `stage-1.md` only. Do not open a
  later stage's spec until the stage before it is final, and do not change a stage
  folder once the next spec is open.
- **Each stage folder is complete and buildable.** `stage-1/` has its own
  `Dockerfile`, `RUN.md`, and source. Stage 2 starts by copying `stage-1/` forward
  and extending the copy; earlier stage folders are never changed after that.
- **The spec is the task.** The coordinator pastes the complete spec into the
  handoff to the implementer. Pointing at a message id or asking a seat to "read
  the room" is not a handoff.
- **Dark-factory run.** The dispatched task is the only human input for that stage.
  From dispatch until the coordinator's final report, no seat asks the human for
  clarification, approval, or confirmation, or pauses waiting for a reply. Seats
  resolve choices from the spec and the repository, or record a concrete blocker.
- **Mandates stay generic.** The factory's mandates (coordinator / implementer /
  reviewer) describe how the factory works — who owns what, how handoffs carry the
  whole task, what makes a reviewer reject work. Nothing in a mandate names
  Koehashi, Napster, Signapse, or Sign-Speak. The spec carries all of that.
  The minimal mandate templates in the BAND repo
  (`challenges/toy/mandates/`) are reusable as-is.

## The stack (corrected — this is the framing the specs use)

- **Sign-Speak** is sign-to-English (recognition). Tested in Stage 1, used in
  Stage 2 if the test passes.
- **Signapse SignStream** is text-to-sign (the signing avatar/video). Used from
  Stage 1.
- **Napster API** is the Omniagent: voice in/out plus a video face. Used from
  Stage 1.
- **Hand Talk is dropped.** Its ASL support was contradictory across its own
  pages, and its avatar signing is mechanical with poor facial expression — and
  the face carries grammar in ASL.

## Submission

Napster API Ignite Hackathon. Registration: done (Nov 21). Submit by Mon Nov 30,
2026, 11:59 PM PT (confirm the time of day on the Napster page at submission):
runnable demo, video of at most 3 minutes, source repository link, summary of at
most 500 words. The official rules say "five (5)" components but enumerate four;
Stage 4 requires the entrant to re-check the contest submission page at submit
time for any additional item, and none is invented. $250 in Napster API credits
per complete eligible entry.

All four stage specs are now written. Builds still run one stage at a time, in
order, and Stage 4 changes no service code.
