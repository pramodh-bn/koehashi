# Running Koehashi

- [On your computer](#on-your-computer)
- [Live mode](#live-mode)
- [Hosting on Railway](#hosting-on-railway)
- [Settings](#settings)
- [One video file](#one-video-file)
- [What is saved, and what is deleted](#what-is-saved-and-what-is-deleted)
- [Events](#events)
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

### Change a delivery: Koehashi Assist

Open <http://localhost:8100/assist>, or use the link on the real-time page. A customer moves Order 4821 to Saturday at a **simulated** delivery desk. Nothing real is booked.

1. Press **REPLAY** and then **Next step** for a written demonstration. The first text says Sunday on purpose, and the customer corrects it. The replay uses no camera and no recognition.
2. For your own turn, press **I agree — start camera**, **Start signing** and **Stop signing**, or press **Type instead**. In mock mode, a fixed sample marked `[MOCK]` appears whatever you sign.
3. Check the text on the card. You can edit it, sign again, clear it and type, or cancel it. The desk gets it only when you press **Approve and send**. If you edit, clear, cancel or sign again an approved answer, the desk's reply to it and the selected time are taken back.
4. Choose one of the two times with **Sign your next answer** or **Type your next answer**, or with its button. If signing fails after you selected a time, select it again. Check the exact time and press **Confirm this time**. Only then does the demo booking change, once.
5. **Start over** brings back the first booking and ends the session.

The desk follows fixed rules in `app/assist/desk.js`. It never guesses: a day other than Saturday is not available, and an answer that is unclear, says "not", or fits both times is asked again. An approved "yes" does not book anything; the button does.

In live mode, the page opens the same kind of real-time session as the real-time page, with the same costs and limits. If recognition fails, the page says so and offers typing. It never switches to samples or to the replay. **It has been run live three times, but no signer has completed the delivery conversation live yet.** See [the live checks](#live-checks-of-the-combined-app).

**ASL clips for the desk's 12 replies.** None exists yet, so every reply is text with the note "ASL clip pending fluent review". To add one, put `KEY.mp4` in `app/assist/clips/`, which Git ignores. After a fluent signer has checked that it says exactly the sentence in `app/assist/clips.js`, set its `status` there to `reviewed` and fill in `reviewer`, `reviewed_at` and `sha256`. If the review, the sentence, the file name or the file does not match, the page shows only the text, never another clip. Because Git ignores the folder, a copy that is deployed from the repository has no clips.

**Private preview of one unreviewed clip.** To look at an ASL clip before a fluent signer has checked it, save it as `app/assist/clips/offer_asl.mp4` and start `python -m app.server --clip-preview`. It must say "We have two delivery times on Saturday. Which one works for you?" While the desk offers the two times, the page shows the clip with the label "PRIVATE PREVIEW — ASL not reviewed by a fluent signer". The desk's own sentences and both exact times stay on the page. This works only on this computer: with `--host 0.0.0.0` or a public host name the server refuses to start, no variable turns it on, and without the option the server does not hand out the file. The preview does not count as a review.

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

The `Dockerfile` runs the web server on any container host. These steps are for [Railway](https://railway.com). The app runs there in mock mode, without a Sign-Speak key, so it cannot spend credit. **Since 2026-12-30 it is open to the public, without an access code**, and each visitor has their own conversation. After deployment, the home page, the separate conversations setting, the request limit and the events in the log were checked. Live mode has not been run there.

1. Create a service from this repository and choose the branch. Railway finds the `Dockerfile` by itself. No Railway configuration file is needed.
2. In **Variables**, set:
   - `KOEHASHI_MODE` to `mock`
   - `KOEHASHI_ACCESS_CODE` only if the server should not be open to everyone. It needs at least 8 characters, and everyone must enter it before they see anything. Give it only to people who may take part, and do not put it in the repository. Live mode on a public address needs one, unless you open it to everyone on purpose (see below).
3. In **Settings**, generate a public domain, set the health check path to `/health`, and keep **one replica**. The conversations are in the server's memory, and a second replica would not know them.
4. Deploy again, so that the server learns its public name from `RAILWAY_PUBLIC_DOMAIN`. With your own domain, set `KOEHASHI_ALLOWED_HOST` to it.
5. Open the HTTPS address, enter the code if you set one, and check that the banner says **MOCK MODE**.

What to know about a hosted server:

- **Each visitor has their own conversation**, unless you change it. A random cookie tells browsers apart, so strangers do not see each other's text or wait for each other. Both pages must be open in **the same browser**. For a demo on two devices, set `KOEHASHI_VISITORS` to `shared`. Then everyone who can open the server shares one conversation, so set an access code as well, or strangers can read it and take part.
- A conversation is dropped after 30 minutes without an open page. There can be 200 at a time. In mock mode, their text is never saved. Live turns and sessions are counted for the whole server, not for each visitor.
- Without the cookie, a visitor can look at the pages but not start a turn, and the page says why.
- **One network address may make 120 requests a minute.** More are refused with status 429 until the minute is over. `/state/speaker`, `/state/deaf` and `/health` are not counted, because open pages ask for the state more than twice a second. Opening a page takes about 7 requests. People behind one address, such as in an office, share the limit; raise `KOEHASHI_MAX_REQUESTS` for them.
- Railway names the visitor's address in the header `X-Real-IP`, and the server uses it there by itself. Behind another proxy, set `KOEHASHI_CLIENT_IP_HEADER`, but only to a header that the proxy always overwrites. Otherwise anyone can get around the limit by sending it.
- The events of the server are in its log. `railway logs` shows them, and [the summary](#events) can read a saved log.
- A restart or a new deployment ends all conversations, removes the records and events saved on the server, and asks everyone for the access code again, if there is one.
- In mock mode, recordings from the two pages go to that server, stay in memory and are dropped. On the real-time page, the camera picture does not leave the browser.
- Live mode on a public address needs `KOEHASHI_MODE=live`, the key as a secret variable, and an access code; without a code, the server refuses to start. Every person with the code can then spend credit, up to the limits. To let **everyone** use live mode without a code, set `KOEHASHI_OPEN_LIVE` to `yes`. Do that only with a key that Sign-Speak itself limits to a fixed amount, because the limits of this server start again with every restart. Also set `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` to `90`, so that a stopping server has time to delete open uploads. Do this only after a decision of the account owner.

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
| `--access-code` | `KOEHASHI_ACCESS_CODE` | none | Asked before anything else. Required for live mode with `0.0.0.0` or a public host name, unless `KOEHASHI_OPEN_LIVE` is `yes`. Prefer the variable, because other programs can see options |
| `--open-live` | `KOEHASHI_OPEN_LIVE` | `no` | `yes`: live mode with a public address starts without an access code, so anyone can spend credit up to the limits. A code that is set is still asked |
| `--visitors` | `KOEHASHI_VISITORS` | `separate` with `0.0.0.0` or a public host name, otherwise `shared` | `separate`: one conversation for each browser. `shared`: one for everyone |
| `--max-requests` | `KOEHASHI_MAX_REQUESTS` | `120` | Requests a minute from one network address, 0 to 100000. `0` is no limit |
| `--client-ip-header` | `KOEHASHI_CLIENT_IP_HEADER` | `X-Real-IP` if `RAILWAY_PUBLIC_DOMAIN` is set, otherwise none | Header in which a trusted proxy names the visitor's address |
| `--max-live-turns` | `KOEHASHI_MAX_LIVE_TURNS` | `10` | Recordings one live server accepts, 1 to 40 |
| `--max-live-sessions` | `KOEHASHI_MAX_LIVE_SESSIONS` | `5` | Real-time sessions one live server opens, 1 to 40 |
| `--max-session-seconds` | `KOEHASHI_MAX_SESSION_SECONDS` | `120` | The page ends a real-time session after this, 1 to 600 |
| `--realtime-model` | `KOEHASHI_REALTIME_MODEL` | `iris.5.glance` | Recognition model of the real-time page |
| `--avatar` | `KOEHASHI_AVATAR` | `on` | `off` opens real-time sessions without the avatar; replies are then text only |
| `--clip-preview` | none, on purpose | off | Shows one ASL clip that no fluent signer has checked, with a label. Refused with `0.0.0.0` or a public host name. See [the Assist page](#change-a-delivery-koehashi-assist) |
| `--out FOLDER` | | a dated folder in `runs/` | Where `record.json` goes. With separate visitors in live mode, each has a folder in it |
| | `KOEHASHI_EVENTS_DIR` | `runs/` | Folder for the events, also of the clip command |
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

**Koehashi Assist with a live signer:** on 2026-12-30, the owner signed on the page in one session. IRIS 5 returned text for two recordings. It read "F is for Fire Fighters", which was not the intended phrase. The signer approved both results unchanged, and both times the desk asked what they need. A typed answer in between was outside what the desk can do, and it said so. The 90-second limit ended the session during a third recording, so no delivery was changed. The cost is estimated at $0.06 to $0.10.

**Koehashi Assist with prerecorded clips:** later that evening, a test script opened the page twice in a browser that showed a clip in place of the camera. It was not a live signer.

| Clip | IRIS 5 returned |
| --- | --- |
| A How2Sign clip (CC BY-NC 4.0) whose English is "Thank you for listening." | Thank you for listening! |
| Commons 2, "Hello1" by E5SUON (CC BY-SA 3.0), converted | Hello! |

Neither clip is about a delivery. The script therefore replaced the text with "I need to change my delivery to Saturday", approved it, chose the second time with its button and confirmed it. Both times the simulated receipt showed Saturday, January 2, 2027, 2:00–4:00 PM Eastern Time (ET) as the new time, and **Start over** brought back the first booking. Each run cost an estimated $0.01.

The desk's replies were text in all three sessions, because no ASL clips exist yet. The cost of these sessions was estimated, not read from Sign-Speak.

These checks show that the parts work together, not how well IRIS 5 understands signing. No fluent signer has signed the delivery request live.

## What is saved, and what is deleted

- **Record of the two pages and of a clip:** `record.json` in a dated folder in `runs/`, updated while the program runs. It holds the text heard, recognized and approved, and for each step the times, statuses, job and file ids, billed seconds, estimated cost and errors.
- **Record of a real-time session:** a file that you save from the page, with the recognized and approved text, replies, times, statuses, seconds used and errors. In it, `opened` means that Sign-Speak accepted the call, and the event `session.created` means that the connection worked.
- **Never saved:** recordings, avatar video, voice, the key, session secrets, links, network addresses, the access code, or Sign-Speak's own error text.
- Records contain what people said, so treat them as private and do not commit them. Git ignores `runs/`.
- Every upload is deleted at Sign-Speak after its step, also after a failure or a cancel. Sign-Speak keeps deleted files for up to 14 days and job results for 30 days, and its terms let it use content to train its models.
- Stop the server with Ctrl+C. It cancels an open turn and deletes its upload first. If the program is killed instead, the ids of files still to delete are in the record.

## Events

The app writes down what happens, to show how people use it: one JSON line for each event in `runs/<date>/events.jsonl` (UTC date). The server also prints each line, so that a hosting log has them. If that output stands still, for example while you select text in a Windows console, the server goes on, and lines that do not fit are only in the file. The clip command only writes to the file.

**An event never holds** words that were spoken, signed or typed, recordings, notes, file names, keys, the access code, links, cookies or network addresses. Every event and its fields are listed in `app/events.py`, and anything else is dropped. The text records above are separate and unchanged.

Every line has `schema` (`koehashi-event`), `v` (1), `seq` (1, 2, 3… in one run of the program), `ts` (UTC), `run` (a random name of that run), `mode` (`mock` or `live`) and `event`. In mock mode, costs are what the made-up lengths would cost live.

| Event | Fields | When |
| --- | --- | --- |
| `server.start` | limits, `access_code` and `separate_visitors` (yes or no) | The server is ready |
| `page.view` | `path` | A page was opened, after the access code if there is one |
| `login.ok`, `login.fail` | | An access code was tried |
| `turn.received` | `side`, `bytes` | A recording arrived |
| `reply.sent` | `chars` | The hearing person's words reached the Deaf page |
| `turn.completed` | `side`, `relative_score`, `stop_to_final_ms`, `billed_seconds`, `cost_usd`, `empty` | The text of a signed turn is ready to check, or the avatar of a spoken turn is ready. `stop_to_final_ms` runs from the arrival of the recording to its text |
| `signer.approved`, `signer.discarded` | `edited` for approved | The signer decided |
| `turn.spoken` | `billed_seconds`, `cost_usd` | The voice for an approved text is ready |
| `turn.failed`, `turn.canceled` | `side`, and `hop` and `code`, or `phase` | A turn ended early |
| `cleanup.done` | `deleted`, `failed` | Uploads were deleted |
| `realtime.session_opened`, `realtime.session_failed` | `code` for failed | The server got permission for a real-time session, or not |
| `limit.reached` | `limit` | No more live turns, live sessions or conversations |
| `rate_limited` | | An address made too many requests. Told once a minute for each address |
| `clip.run` | `outcome`, `relative_score`, `billed_seconds`, `cost_usd` | The clip command finished |
| `consent.given`, `device.failed`, `record.start`, `record.stop`, `review.edit`, `approve.click` (`edited`), `discard.click`, `reply.click` (`chars`), `avatar.play`, `session.end`, `record.save` | `path` | Reported by a page |
| `realtime.session_closed` (`reason`), `realtime.avatar_requested`, `realtime.avatar_done` (`outcome`) | `path` | Reported by the real-time page, because its video does not pass through this server |
| `assist.view`, `assist.recognized`, `assist.edit`, `assist.resign`, `assist.type`, `assist.cancel`, `assist.approve` (`edited`, `source`), `assist.clarify` (`reply`), `assist.offer`, `assist.slot_selected` (`slot`), `assist.confirm` (`slot`), `assist.receipt` (`slot`), `assist.reset`, `assist.replay_started`, `assist.clip_play` (`reply`), `assist.clip_fallback` (`reply`, `why`), `assist.error` (`reason`) | `path` | Reported by the Assist page. `reply` is the name of a desk sentence. The steps inside a replay are not reported |

Pages report to `POST /events`, which accepts only the events in the last three rows. A visitor with technical skill could send false ones, so trust the server's own events more.

```
python -m app.events_summary runs/2026-12-30/events.jsonl
```

This prints the counts, the errors, and a funnel from opening a page to replying. It counts actions, not people. It also reads a saved hosting log, and leaves out lines that are not events.

## When something goes wrong

- The page or command names the step that failed. No text is made up, and the text so far stays.
- Busy replies (429, 503) are tried at most 3 times. Lost answers and error 500 are repeated only for requests that cannot create or bill anything twice. Other refusals are not repeated.
- An upload gets 60 seconds to become ready and a job gets 5 minutes. A job that takes longer is canceled; work already done may be billed.
- If the deletion of an upload cannot be confirmed, the page or command says so.
- If an account cannot use the real-time avatar, a session may fail to open. `--avatar off` tests recognition alone.
- "Too many requests": wait a minute, or raise `--max-requests`.
- "This server does not answer to this address": the host name is not in `--allowed-host`.

## Limits

- **No signer has completed the delivery conversation on the Assist page live yet.** [Its three live sessions](#live-checks-of-the-combined-app) were one attempt by a live signer, which IRIS 5 did not read as intended, and two prerecorded clips. Its desk, order and bookings are made up. It understands only a few ways to say each thing and asks again otherwise. No fluent signer has checked its wording or its flow.
- **The two turn pages of this combined app and the avatar on its real-time page have not been run live yet.** Its clip command and the recognition on its real-time page have, [with one prerecorded clip each](#live-checks-of-the-combined-app), and so has the Assist page. The other live results above and in the [README](README.md) come from the earlier separate programs.
- With separate visitors, both pages must be open in the same browser, and nobody can invite another device.
- The limit on requests does not stop an attack from many addresses, and large uploads from many people at once can use up the memory of a small server.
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
python -m unittest tests.test_events
python -m unittest tests.test_public
python -m unittest tests.test_assist
node --test tests/realtime_state.test.mjs
node --test tests/assist.test.mjs
python -m tests.browser_pages
python -m tests.browser_realtime
python -m tests.browser_events
python -m tests.browser_assist
```

The browser checks need Edge or Chrome and use a fake camera and microphone. Some clip tests need ffmpeg, and the rules of the real-time and Assist pages need Node. What is missing is skipped.
