# How this app was built

Koehashi was first built in stages, each in its own folder. On 2026-12-29 the working parts were brought together in `app/`, and the stage folders were removed from this branch. Nothing is lost: every stage is still in the git history and on its own branch.

| Stage | Branch | Commit | What it was | Where it is now |
| --- | --- | --- | --- | --- |
| 1 | `stage-1` | `50f5eb1` | One-way relay: a hearing person's message signed in a video (Napster, Signapse) | Not in this app |
| 2 | none | | Planned return direction. Skipped, because no recognition key was available then | Replaced by stages 6 to 9 |
| 3 | `stage-3` | `1033ddf` | Relay call screen and demo video | Not in this app |
| 4 | `stage-4` | `7641cfb` | An earlier competition entry, in November 2026 | Not in this app |
| 5 | `stage-5`, then `stage-5-capacity` | `f62e669`, `11e0b55` | Scripted simulation with prerecorded clips and supplied captions | Not in this app |
| 6 | `stage-6-iris-realtime` | `fb93249` | Real-time signing with IRIS 5, signer approval, avatar replies | `/realtime`, `app/realtime.py` |
| 7 | `stage-7-roundtrip-poc` | `e7c1b6f` | One command through all four Sign-Speak steps | Its client, retries, costs and cleanup are `app/vendor.py` and `app/steps.py`. The command itself is only on that branch |
| 8 | `stage-8-two-app-loop` | `b466219` | Conversation on two pages | `/speaker`, `/deaf`, `app/conversation.py` |
| 9 | `stage-9-clip-translate` | `9f14556` | IRIS 5 on a video file | `python -m app.clip`, `app/clip.py` |

Stages 1 to 5 use other vendors and are not part of the IRIS 5 Hackathon work. Stages 6 to 9 are.

Commit `9f14556` is the last one with every folder, including the stage specifications (`koehashi-spec/`), the agent instructions (`agents/`) and the documents of the November entry (`SUBMISSION.md`, `SUMMARY.md`).

To look at an old version without changing this one:

```
git worktree add ../koehashi-stage-7 stage-7-roundtrip-poc
```

## What changed when the parts were combined

- One server and one set of pages replace two programs on two ports, and there is one key loader and one Sign-Speak client instead of two.
- New: a home page, hosting settings, an access code, and checks of the host name.
- IRIS 5 job requests hold only the model and the video. An optional setting for the reply format was dropped.
- Live mode without a key now stops at the start instead of showing a page that cannot connect.
- The links to the stage 5 simulation were removed.
- A mock server that runs for a long time keeps only its latest 40 turns and forgets deleted recordings.
- Text with half a character, such as a cut-off emoji, could block a conversation. That was fixed.
