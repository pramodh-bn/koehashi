# Koehashi

**Koehashi Assist lets a Deaf person use customer service in American Sign Language, and check every word before the service desk sees it.** [Sign-Speak IRIS 5](https://sign-speak.com) turns their signing into an English draft. They correct it, sign again or type instead. Only the text they approve is sent.

Built for the Sign-Speak IRIS 5 Hackathon.

**Try it now, free, with no key and nothing to install:** <https://koehashi-production.up.railway.app/assist>. Choose **REPLAY — prerecorded demo, not live recognition**, then **Next step**.

**Demo film:** the link will be added here.

## What it does

- **Change a delivery: Koehashi Assist** (`/assist`). A Deaf customer moves a delivery at a **simulated** service desk, by signing or typing. The desk follows fixed rules: it offers two exact Saturday times, never guesses one, and changes nothing until the customer confirms. Then it shows a simulated receipt. No real delivery is booked.
- **A labeled replay** on the same page. It is scripted: the draft says Sunday on purpose, and you see how it is corrected before the desk gets it.
- **Sit at one screen, in real time** (`/realtime`). A Deaf person signs, checks the text and approves it, and a voice says it. The hearing person types a reply, and Sign-Speak's signing avatar signs it next to the text.
- **Take turns on two pages** (`/speaker` and `/deaf`), with speech on one side and signing on the other.
- **Read a video file.** One command sends one short clip to IRIS 5 and prints exactly what comes back.

## How to test it

| | What you need | What is real |
| --- | --- | --- |
| **1. Public demo** | A browser | The pages and the approval steps. Recognition and avatar are stand-ins |
| **2. On your computer** | Python 3.12 or newer, and Edge or Chrome | The same |
| **3. Full version, live** | **Your own Sign-Speak secret key and credits** | IRIS 5 recognition and the signing avatar. The desk stays simulated |

### 1. Public demo, no key

1. Open <https://koehashi-production.up.railway.app/assist>.
2. Choose **REPLAY — prerecorded demo, not live recognition**, then **Next step** until the end.
3. To do it yourself, choose **Close the replay**, then **Type instead**. Type `I want to change my delivery to Saturday.`, approve it, pick a time and confirm it.

This site runs in **mock mode**. It has no Sign-Speak key, so nothing done there is recognized, signed or charged. If you turn on the camera, a fixed sample marked as mock appears; your signing is not read.

### 2. On your computer, no key

```
python -m app.server
```

Open <http://localhost:8100/assist>. This is mock mode too, and there is nothing to install.

### 3. Full version: needs a Sign-Speak secret key

**Real recognition of signing and the signing avatar work only with a Sign-Speak secret key and credits.** Get the key from Sign-Speak and set it as an environment variable for the server, which reads `os.environ["SIGN_SPEAK_API_KEY"]`. Then run:

```
python -m app.server --live --max-live-sessions 2 --max-session-seconds 90
```

- Open `/assist` for the delivery, or `/realtime` for the signing avatar.
- **This spends credit.** We estimate about $0.25 for each minute of real-time signing and $0.60 for each minute the avatar signs. Add `--avatar off` to do without the avatar. The two limits in the command are the app's own; a restart resets the count.
- **Keep the key on the server.** Never put it in the pages, in this repository or in a message.
- While a session is open, the camera video goes to Sign-Speak. The page says so before the camera turns on.

[RUN.md](RUN.md) explains live mode, hosting, settings, costs and the automatic tests, which need no key.

## What has been seen live

**No fluent signer has completed the delivery conversation live yet.** These are live results of the combined app, from 2026-12-29 to 2026-12-31:

- **Koehashi Assist with a live signer:** one session. IRIS 5 returned "F is for Fire Fighters", which is not what the signer meant. The signer approved it unchanged, and the simulated desk did not guess: it asked what they need. The session reached its time limit before a request got through.
- **Koehashi Assist with prerecorded clips:** two runs, with a clip in place of the camera. IRIS 5 returned "Thank you for listening!" and "Hello!", which fit the clips. Neither clip is about a delivery, so a test script replaced the text with a delivery request, approved it, chose a time and confirmed it. Both runs reached the simulated receipt.
- **Clip command and real-time page:** one prerecorded clip each. IRIS 5 returned "Hello! Hello!" for a sign said to mean "hello", and "Thank you for listening." for a clip whose English is the same.
- **Real-time page with the avatar:** on 2026-12-31, with a prerecorded clip in place of the camera, IRIS 5 returned "Hello!" 1.1 seconds after Stop. The avatar then signed the typed reply "How can I help you today?". No fluent signer has checked that signing.
- **A synthetic delivery request:** Sign-Speak's avatar was given the English "Can I change my delivery to Saturday?". Sent as a recorded file, IRIS 5 returned "Can I adjust my delivery Saturday?". The one time the same clip was shown to the live page as a camera, no text came back.

**The two turn pages of the combined app have not been run live yet.** [RUN.md](RUN.md#live-checks-of-the-combined-app) has the details of the checks up to 2026-12-30.

The other results are from 2026-12-29, from the separate programs that came before the combined app:

- **Turns on two pages:** one session, with one person using both pages. All four recordings came back as text. Of the two signed ones, the signer reported one match and one that was only partly right. A signed turn took 13 to 17 seconds.
- **Real time:** two recorded sessions returned text for five recordings, 1 to 3 seconds after Stop. The signer approved four and discarded one, but what they meant to sign has not been confirmed, and one approved text makes little sense. In an earlier session, the signer reported that the text did not match. Sign-Speak reported that the avatar signed one reply; nobody has confirmed yet that it was seen.
- **Video files:** six clips with a mixed result, listed in [RUN.md](RUN.md).

This is far too little to say how well IRIS 5 understands signing, and we make no such claim.

## Honest limits

- The avatar is AI, not a human interpreter. No fluent signer has checked its signing.
- Every step can be wrong, and IRIS 5 sometimes returns no text at all. The relative score that Sign-Speak returns does not say whether the text is right.
- On your own computer, a server holds **one conversation, shared by everyone who can open it**. A public server keeps **one for each browser**, so there both pages must be open in the same browser. Nobody can invite another device yet.
- The desk of Koehashi Assist is simulated and knows one order, one day and two times. Its replies are text. ASL clips of them are not shown until a fluent signer has checked them; one unchecked clip can be previewed on your own computer only, with a label.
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
