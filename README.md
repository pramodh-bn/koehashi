# Koehashi

A hearing person and a Deaf person talk to each other, each in their own language, with [Sign-Speak IRIS 5](https://sign-speak.com). **The Deaf person decides what is said for them:** the text that IRIS 5 reads from their signing is shown to them first, and nothing is spoken until they have corrected or approved it.

Built for the Sign-Speak IRIS 5 Hackathon.

## What it does

- **Take turns on two pages.** The hearing person speaks on one page, and an AI avatar signs the text on the other. The Deaf person signs to the camera, checks the text and approves it, and a voice says it on the hearing page.
- **Sit at one screen, in real time.** IRIS 5 reads the signing over a live connection while the camera is on. The signer still approves the text. The hearing person types a reply, and the avatar signs it.
- **Change a delivery: Koehashi Assist.** A Deaf customer moves a delivery at a simulated service desk, by signing or typing. They correct the text before the desk sees it, and confirm the exact time before anything is booked. Every booking is made up. A replay, labeled as one, shows how a wrong day is corrected.
- **Read a video file.** One command sends one short clip to IRIS 5 and prints exactly what comes back.

## Try it

You need Python 3.12 or newer and Edge or Chrome. There is nothing to install.

```
python -m app.server
```

Open <http://localhost:8100/>. This is **mock mode**: a stand-in on your computer plays Sign-Speak, answers with fixed samples marked as mock, recognizes and signs nothing, and costs nothing. [RUN.md](RUN.md) explains live mode, hosting, settings, costs and tests.

There is also a public copy in mock mode, open to anyone without an access code. It has no Sign-Speak key, so nothing done there is recognized, signed or charged. Each visitor has their own conversation.

## What has been seen live

**No fluent signer has completed the delivery conversation live yet.** These are the live results of the combined app, all from 2026-12-29 and 2026-12-30:

- **Koehashi Assist with a live signer:** one session. IRIS 5 returned "F is for Fire Fighters", which is not what the signer meant. The signer approved it unchanged, and the simulated desk did not guess: it asked what they need. The session reached its time limit before a request got through.
- **Koehashi Assist with prerecorded clips:** two runs, with a clip in place of the camera. IRIS 5 returned "Thank you for listening!" and "Hello!", which fit the clips. Neither clip is about a delivery, so a test script replaced the text with a delivery request, approved it, chose a time and confirmed it. Both runs reached the simulated receipt.
- **Clip command and real-time page:** one prerecorded clip each. IRIS 5 returned "Hello! Hello!" for a sign said to mean "hello", and "Thank you for listening." for a clip whose English is the same.

**The avatar on its real-time page and its two turn pages have not been run live yet.** [RUN.md](RUN.md#live-checks-of-the-combined-app) has the details.

The other results are from 2026-12-29, from the separate programs that came before the combined app:

- **Turns on two pages:** one session, with one person using both pages. All four recordings came back as text. Of the two signed ones, the signer reported one match and one that was only partly right. A signed turn took 13 to 17 seconds.
- **Real time:** two recorded sessions returned text for five recordings, 1 to 3 seconds after Stop. The signer approved four and discarded one, but what they meant to sign has not been confirmed, and one approved text makes little sense. In an earlier session, the signer reported that the text did not match. Sign-Speak reported that the avatar signed one reply; nobody has confirmed yet that it was seen.
- **Video files:** six clips with a mixed result, listed in [RUN.md](RUN.md).

This is far too little to say how well IRIS 5 understands signing, and we make no such claim.

## Honest limits

- The avatar is AI, not a human interpreter. No fluent signer has checked its signing.
- Every step can be wrong. The relative score that Sign-Speak returns does not say whether the text is right.
- On your own computer, a server holds **one conversation, shared by everyone who can open it**. A public server keeps **one for each browser**, so there both pages must be open in the same browser. Nobody can invite another device yet.
- The desk of Koehashi Assist is simulated and knows one order, one day and two times. Its replies are text; no ASL clips of them exist yet.
- It is a prototype. Do not use it where a mistake could hurt someone, such as in medical or legal situations.

## Privacy

- The Sign-Speak key stays on the server. The browser gets only a secret that opens one real-time session and expires after a minute.
- Recordings are held in memory and never written to disk, and each upload to Sign-Speak is deleted after its step. Sign-Speak keeps deleted files for up to 14 days and job results for 30 days, and its terms let it use content to train its models. The pages explain that Sign-Speak may keep and use a recording before a camera or microphone is turned on.
- Only a text record is saved, on the computer that runs the app. A public server in mock mode does not save even that.
- To learn how people use it, the app counts events such as opened pages, pressed buttons, times, scores, costs and errors. They hold no words, names, keys, links or network addresses. [RUN.md](RUN.md#events) lists them.

## Where things are

| Path | What |
| --- | --- |
| `app/` | The program: Python standard library and plain JavaScript, no other packages |
| `tests/` | Offline tests, including both page suites in a real browser |
| [RUN.md](RUN.md) | How to run, host and test it |
| [docs/STAGE-HISTORY.md](docs/STAGE-HISTORY.md) | How it was built, and where the earlier versions are |

## Use of AI

The code, tests and documents were written with AI coding agents, following the entrant's direction and product decisions. The entrant took part in the live tests as the signer.
