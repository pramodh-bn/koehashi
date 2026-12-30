# Running Koehashi

- [On your computer](#on-your-computer)
- [Live mode](#live-mode)
- [Hosting on Railway](#hosting-on-railway)
- [Settings](#settings)
- [One video file](#one-video-file)
- [What is saved, and what is deleted](#what-is-saved-and-what-is-deleted)
- [When something goes wrong](#when-something-goes-wrong)
- [Limits](#limits)
- [Tests](#tests)

## On your computer

You need Python 3.12 or newer and Edge or Chrome. Run every command from the folder that holds this file.

```
python -m app.server
```

Open <http://localhost:8100/>. Use `localhost`, because browsers allow a camera and microphone only there or on HTTPS. Press Ctrl+C to stop.

This is mock mode. A stand-in on this computer plays Sign-Speak. Its answers are fixed samples marked as mock; nothing is recognized, signed or charged. On the two pages, the mock voice is silence. On the real-time page, the browser's own voice really says the text that you approve, which is a sample starting with `[MOCK]` unless you change it.

### Take turns on two pages

Open **I am the hearing person** and **I am the Deaf person** side by side.

1. On each page, read the notice and turn on the microphone or camera.
2. Hearing page: **Start speaking**, say something, **Stop speaking**. The text and the avatar appear on the Deaf page.
3. Deaf page: **Start signing**, sign, **Stop signing**. The recognized text appears only there. Meanwhile the hearing page says "The signer is checking the text."
4. Change the text if needed, then **Approve and say it**. The hearing page shows it and plays the voice. **Discard** says nothing.

Only one person acts at a time, and either may start. A recording stops by itself after 30 seconds. **Cancel this turn** stops the running job and deletes the upload. If a page closes while recording, the other person can start after at most 50 seconds.

### Sit at one screen, in real time

Open **Real-time signing on one page**.

1. Read the notice, then press **I agree - start camera** and wait for "Ready".
2. **Start signing**, sign, **Stop signing**. Compare the text with what you meant and correct it.
3. **Approve and say it**. Only the approved text is spoken, with the browser's own voice.
4. Type a reply on the hearing side and press **Send reply**. The text appears at once, and the avatar signs it. Try **Stop the avatar** and **Sign it again**. A new reply replaces the one being signed.
5. **End session**, then **Save session record**. This record exists only in the page until you save it.

## Live mode

Live mode uses Sign-Speak credit. Run it only when the owner of the account has approved it and the people on camera and microphone have agreed.

```
python -m app.server --live
```

The pages then say **LIVE**. The key stays in the server. The program looks for it in its own environment first and then, on Windows, in the saved User environment variables. Without a key, it stops with exit code 2 and sends nothing. The variable is:

```text
SIGN_SPEAK_API_KEY=
```

> **For testers:** removing the key from the terminal is not enough on a computer where it is saved for the Windows user, because the program finds it there. Set `KOEHASHI_KEY_SOURCE=process` to ignore the saved one.

### Costs

Estimates, from the rates of 2026-12-29. The usage page of the Sign-Speak account shows the real charge.

| Step | US dollars a minute |
| --- | --- |
| IRIS 5 (`iris.5.glance`), recording / real time | 0.125 / 0.25 |
| Avatar (`slg.3.md`), video / real time | 0.40 / 0.60 |
| Speech to text (`asr.1`) | 0.01 |
| Text to speech | 0.03 |

- One short exchange on the two pages, both directions, costs about $0.02 to $0.05. A turn that uses the full 30 seconds can cost about $0.20 or more.
- One server accepts at most 10 recordings and opens at most 5 real-time sessions of 2 minutes. Restarting it resets both counts, so add up the runs yourself.

### A live session on the two pages, step by step

1. Sit where your face, both hands and your upper body are in view, with light in front of you and a plain background.
2. Start with `python -m app.server --live --max-live-turns 4`. Check that both pages say **LIVE**.
3. Hearing page: record one short sentence, such as "Good morning. How are you?". Check the text and watch the avatar. Try **Play at half speed**.
4. Deaf page: sign **one phrase** in one recording.
5. Compare the text with what you signed. Correct it, or discard it and sign again. Write down what you signed, because the record holds only what IRIS 5 returned and what you approved.
6. **Approve and say it**, and listen on the hearing page.
7. Press Ctrl+C and keep `record.json`.

Stop after the same failure happens twice.

## Hosting on Railway

The `Dockerfile` runs the web server on any container host. These steps are for [Railway](https://railway.com). The app was deployed there on 2026-12-29 in mock mode, with an access code and without a Sign-Speak key. The health check, the access code and the home page worked. Live mode has not been run there.

1. Create a service from this repository and choose the branch. Railway finds the `Dockerfile` by itself. No Railway configuration file is needed.
2. In **Variables**, set:
   - `KOEHASHI_MODE` to `mock`
   - `KOEHASHI_ACCESS_CODE` to a code of at least 8 characters. Everyone must enter it before they see anything. Give it only to people who may take part, and do not put it in the repository.
3. In **Settings**, generate a public domain, set the health check path to `/health`, and keep **one replica**. The conversation is in the server's memory, so two replicas would be two conversations.
4. Deploy again, so that the server learns its public name from `RAILWAY_PUBLIC_DOMAIN`. With your own domain, set `KOEHASHI_ALLOWED_HOST` to it.
5. Open the HTTPS address, enter the code, and check that the banner says **MOCK MODE**.

What to know about a hosted server:

- **One server holds one conversation. Everyone with the code shares it**, sees its text and can act in it. There are no rooms.
- A restart or a new deployment ends the conversation, removes its record and asks everyone for the code again.
- In mock mode, recordings from the two pages go to that server, stay in memory and are dropped. On the real-time page, the camera picture does not leave the browser.
- Live mode on a public address needs `KOEHASHI_MODE=live`, the key as a secret variable, and an access code; without a code, the server refuses to start. Every person with the code can then spend credit, up to the limits. Also set `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` to `90`, so that a stopping server has time to delete open uploads. Do this only after a decision of the account owner.

To try the image on your computer:

```
docker build -t koehashi .
docker run --rm -p 8100:9000 -e PORT=9000 -e KOEHASHI_ACCESS_CODE=choose-your-own koehashi
```

## Settings

An option wins over its variable, and the variable wins over the default. A value that cannot be used is named, and nothing starts.

| Option | Variable | Default | Meaning |
| --- | --- | --- | --- |
| `--live` | `KOEHASHI_MODE` | `mock` | `mock` or `live` |
| `--host` | `KOEHASHI_HOST` | `127.0.0.1` | `0.0.0.0` also answers other computers |
| `--port` | `PORT` | `8100` | `0` takes any free port |
| `--allowed-host` | `KOEHASHI_ALLOWED_HOST` | `RAILWAY_PUBLIC_DOMAIN`, if set | Public host names, separated by commas. All others except `localhost` and `127.0.0.1` are refused |
| `--access-code` | `KOEHASHI_ACCESS_CODE` | none | Asked before anything else. Required for live mode with `0.0.0.0` or a public host name. Prefer the variable, because other programs can see options |
| `--max-live-turns` | `KOEHASHI_MAX_LIVE_TURNS` | `10` | Recordings one live server accepts, 1 to 40 |
| `--max-live-sessions` | `KOEHASHI_MAX_LIVE_SESSIONS` | `5` | Real-time sessions one live server opens, 1 to 40 |
| `--max-session-seconds` | `KOEHASHI_MAX_SESSION_SECONDS` | `120` | The page ends a real-time session after this, 1 to 600 |
| `--realtime-model` | `KOEHASHI_REALTIME_MODEL` | `iris.5.glance` | Recognition model of the real-time page |
| `--avatar` | `KOEHASHI_AVATAR` | `on` | `off` opens real-time sessions without the avatar; replies are then text only |
| `--out FOLDER` | | a dated folder in `runs/` | Where `record.json` goes |
| | `KOEHASHI_KEY_SOURCE` | | `process` ignores the key saved in Windows |
| | `SIGN_SPEAK_BASE_URL` | the official address | A test stub on this computer. Any other address is refused, and the key saved in Windows is never sent to a stub |

## One video file

```
python -m app.clip CLIP.mp4
python -m app.clip CLIP.mp4 --live --note "Said to mean: ... Source: ... License: ..."
```

The first command is mock mode: the clip is checked but not read, and the text is a labeled sample. The second sends the clip to IRIS 5 once and prints exactly what comes back. A 10-second clip costs about $0.02, and the command prints an estimate first.

| Option | Meaning |
| --- | --- |
| `--live` | Send the clip to the real Sign-Speak API. Uses credit |
| `--note "..."` | What the clip is said to mean, its source and its license. Saved in the record and **never sent** |
| `--out FOLDER` | A new folder for `record.json` |

**Only send clips you are allowed to send:** public domain, a license that permits it, or the creator's permission. Being able to download a video is not permission. Send no videos of people who have not agreed, and do not add clips to this repository. Clips of 5 to 15 seconds with one signer in view work best. Avoid text in the picture, because IRIS 5 might use it.

- **Before sending:** at most 60 seconds and 100 MB. The type is recognized by content, not by name. Empty, cut-off and non-video files are refused.
- **Only the picture is sent**, if [ffmpeg](https://ffmpeg.org) is installed. Sound, subtitles, titles, locations and other stored information are left out. The picture of an MP4 file is copied unchanged; MOV, 3GP, WebM, MKV and AVI are converted. Your file is only read. Captions stored inside the picture data itself are not removed.
- **Without ffmpeg**, only MP4 works, and the file is sent with everything stored in it. The command warns about that.
- IRIS 5 gets no hint, no note and not the file name.
- The exit code is 0 only when IRIS 5 finished and the upload was deleted. It is 2 when nothing was sent, and 1 otherwise.

### What IRIS 5 returned for six clips

Each was sent once, on 2026-12-29, for about $0.07 in total. All uploads were deleted. These runs used the earlier separate clip program.

| Clip | Claimed meaning | IRIS 5 returned | Compared | Relative score |
| --- | --- | --- | --- | --- |
| Demo 1 | How are you | How are you? | Right | 0.916 |
| Demo 2 | I am hungry can you give me food please | I'm hungry. Can you give me some food, please? | Right, other words | 0.969 |
| Demo 3 | How do I get to the store from here | How do I get to the store from here? | Right | 0.989 |
| Commons 1 | BOOK. B-O-O-K. My daughter and I read everyday together. BOOK. | Book Every day, my daughter and I read a book. | Mostly right: "together" and the spelled B-O-O-K are missing, and the last 4 seconds gave nothing | 0.985 |
| Commons 2 | hello | Hello! Hello! | Right, but returned twice | 0.973 |
| Commons 3 | about | No text | Missed; still billed | None |

- The demo clips are weak evidence. They appear to be Sign-Speak's own demo videos, and IRIS 5 may have been trained on similar ones.
- Commons 1 scored 0.985 with parts missing. That is why the signer must approve the text before anyone relies on it.
- Six clips do not measure how well IRIS 5 understands signing. The claimed meanings come from file names and descriptions, and nobody fluent has checked the comparison.
- Before showing a demo clip anywhere, confirm its source and license. With a Commons clip, name the author and license and say that it was converted: "ASL BOOK" by Richard Goodrow (CC BY 3.0), "Hello1" by E5SUON (CC BY-SA 3.0), "About- General sign" by Underresearched (CC BY-SA 3.0).

### Live checks of the combined app

**Clip command:** later on 2026-12-29, `python -m app.clip` sent Commons 2 ("Hello1") once more, to check that the combined app works live. IRIS 5 again returned "Hello! Hello!", with a relative score of 0.973. Sign-Speak billed 2.32 seconds, which is an estimated $0.0048, and the upload was deleted.

**Real-time page:** on 2026-12-30, a prerecorded clip was played into the page through the OBS Virtual Camera. It was not a live signer. The clip is from How2Sign (CC BY-NC 4.0), and its English is "Thank you for listening." IRIS 5 returned exactly that, 0.96 seconds after Stop, with a relative score of only 0.290. Sign-Speak counted 1.8 seconds, which is an estimated $0.0075. The session reached its 90-second limit before a reply was sent, so the avatar was not tested. Three more sessions were opened that night without a saved record, so what they returned and used is not known.

These two checks show that the command and the recognition on the real-time page work, not how well IRIS 5 understands signing.

## What is saved, and what is deleted

- **Record of the two pages and of a clip:** `record.json` in a dated folder in `runs/`, updated while the program runs. It holds the text heard, recognized and approved, and for each step the times, statuses, job and file ids, billed seconds, estimated cost and errors.
- **Record of a real-time session:** a file that you save from the page, with the recognized and approved text, replies, times, statuses, seconds used and errors. In it, `opened` means that Sign-Speak accepted the call, and the event `session.created` means that the connection worked.
- **Never saved:** recordings, avatar video, voice, the key, session secrets, links, network addresses, the access code, or Sign-Speak's own error text.
- Records contain what people said, so treat them as private and do not commit them. Git ignores `runs/`.
- Every upload is deleted at Sign-Speak after its step, also after a failure or a cancel. Sign-Speak keeps deleted files for up to 14 days and job results for 30 days, and its terms let it use content to train its models.
- Stop the server with Ctrl+C. It cancels an open turn and deletes its upload first. If the program is killed instead, the ids of files still to delete are in the record.

## When something goes wrong

- The page or command names the step that failed. No text is made up, and the text so far stays.
- Busy replies (429, 503) are tried at most 3 times. Lost answers and error 500 are repeated only for requests that cannot create or bill anything twice. Other refusals are not repeated.
- An upload gets 60 seconds to become ready and a job gets 5 minutes. A job that takes longer is canceled; work already done may be billed.
- If the deletion of an upload cannot be confirmed, the page or command says so.
- If an account cannot use the real-time avatar, a session may fail to open. `--avatar off` tests recognition alone.
- "This server does not answer to this address": the host name is not in `--allowed-host`.

## Limits

- **The two turn pages of this combined app and the avatar on its real-time page have not been run live yet.** Its clip command and the recognition on its real-time page have, [with one prerecorded clip each](#live-checks-of-the-combined-app). The other live results above and in the [README](README.md) come from the earlier separate programs.
- A server holds one conversation, shared by everyone who can open it.
- The two pages are turn-based: each turn waits for Sign-Speak. The real-time page has no speech input; the hearing person types.
- The avatar is AI, not a human interpreter. No signer has checked its signing, and nobody approves it before it is shown.
- The relative score helps compare results. It does not say whether the text is right.
- The access code is one shared code, not a login for each person. Wrong codes are answered slowly, one after the other.
- Only `localhost` and HTTPS pages get a camera or microphone, so another computer in the same network needs HTTPS.

## Tests

All tests run offline with made-up keys. They never contact Sign-Speak and never read a saved key.

```
python -m unittest
```

That is everything, and takes a few minutes. The parts can run on their own, and side by side:

```
python -m unittest tests.test_vendor
python -m unittest tests.test_conversation
python -m unittest tests.test_realtime
python -m unittest tests.test_clip
python -m unittest tests.test_server
python -m unittest tests.test_repository
node --test tests/realtime_state.test.mjs
python -m tests.browser_pages
python -m tests.browser_realtime
```

The browser checks need Edge or Chrome and use a fake camera and microphone. Some clip tests need ffmpeg, and the rules of the real-time page need Node. What is missing is skipped.
