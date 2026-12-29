# Stage 8: a conversation on two pages

New for the IRIS 5 Hackathon. A hearing person and a Deaf person take turns, each on their own page:

- **Hearing person speaks:** recording → text (`asr.1`) → an AI avatar signs that text on the Deaf person's page (`slg.3.md`).
- **Deaf person signs:** recording → text from IRIS 5 (`iris.5.glance`) → the signer corrects, approves or discards it → a voice says the approved text on the hearing person's page (`/v1/audio/speech`).

It uses Stage 7's code for every Sign-Speak step and does not change Stages 1-7.

**Status: tested offline only, with a stand-in for Sign-Speak. No live conversation has been run.**

## Run it

You need Python 3 and Edge or Chrome, and nothing else.

```
python stage-8/server.py
```

Open `http://localhost:8100/speaker` in one window and `http://localhost:8100/deaf` in another, side by side on the same computer. Use `localhost`, because browsers allow a camera and microphone only there or on HTTPS.

This is mock mode. A stand-in on this computer plays Sign-Speak. It answers every recording with the same sample sentence, marked `[mock]`; nothing is recognized, signed or spoken, and nothing is charged.

1. On each page, read the notice and turn on the microphone or camera.
2. Hearing page: **Start speaking**, say something, **Stop speaking**. The text and the test avatar appear on the Deaf page.
3. Deaf page: **Start signing**, sign, **Stop signing**. The recognized text appears there only. Meanwhile the hearing page says "The signer is checking the text."
4. Change the text if needed, then **Approve and say it**. The hearing page shows it and plays the voice.

| Option | Meaning |
| --- | --- |
| `--live` | Use the real Sign-Speak API. Uses credit. |
| `--max-live-turns N` | Recordings one live server accepts, 1 to 40. The default is 10. |
| `--port N` | The default is 8100. |
| `--out FOLDER` | Folder for `record.json`. The default is a dated folder in `stage-8/runs/`, which git ignores. |

## The rules of a turn

- Only one person acts at a time. Either may start when nobody is acting.
- A recording stops by itself after 30 seconds.
- **Cancel this turn** stops the running job and deletes the upload. Work already done may be billed.
- The recognized text is sent only to the Deaf person's page. The hearing page gets the text after approval.
- If a page closes while recording, the turn is dropped. The other person can start after at most 50 seconds.

These rules separate the two pages of one conversation. They are not a login: anyone at this computer can open either page.

## Live mode

Only run this when a live session has been released, with a signer who agreed to it.

```
python stage-8/server.py --live
```

- The page says **LIVE** in green and shows the limit on live turns. The server stops accepting recordings at that limit.
- Estimated cost at the 2026-12-29 rates: one short exchange, both directions, is about $0.02 to $0.05. The avatar costs the most, $0.40 per minute of signing. A turn that uses the full 30 seconds can cost about $0.20 or more.
- `SIGN_SPEAK_BASE_URL` may point to a test stub on this computer. Any other address is refused, and the key saved in Windows is never sent to a stub.
- The key stays in the server. The program looks for it in its own environment first and then, on Windows, in the saved User environment variables. Set `KOEHASHI_KEY_SOURCE=process` to ignore the saved one. Without a key, the command stops and sends nothing. The variable is:

```text
SIGN_SPEAK_API_KEY=
```

### Live session, step by step

1. Sit where your face, both hands and your upper body are in view, with light in front of you and a plain background. Dim light can spoil recognition.
2. Start the server with `--live --max-live-turns 4`. Open both pages and check that the banner says **LIVE**.
3. Hearing page: record one short sentence, such as "Good morning. How are you?". Check the text and watch the avatar on the Deaf page. Try **Play at half speed**.
4. Deaf page: press **Start signing**, sign **one phrase**, then press **Stop signing**. Do not sign several phrases in one recording.
5. Compare the recognized text with what you signed. Correct it, or discard it and sign again. Write down what you signed, because the record holds only what IRIS 5 returned and what you approved.
6. Press **Approve and say it** and listen on the hearing page.
7. Press Ctrl+C in the terminal. Keep `record.json`, and compare its estimate with the usage page of the Sign-Speak account.

If a step fails, both pages name it. Stop after the same failure happens twice.

## What is saved

`record.json` is updated during the conversation. It holds the text heard, the text IRIS 5 recognized and the text the signer approved. For each step it has the times, HTTP and job statuses, job and file ids, billed seconds, estimated cost and errors. Recordings, the avatar video and the voice are never written to disk. The key, download links and Sign-Speak's error text are not saved either.

Each upload is deleted from Sign-Speak when its recording has been processed, also after a failure or a cancel. If that cannot be confirmed, both pages say so, and the file ids are in the record. Stop the server with Ctrl+C: it cancels an open turn and deletes its upload first. Closing the terminal window skips that; the ids of files still to delete are then in the record.

Speech has no usage figure in the API reply, so its billed seconds are the length of the audio received. Costs are estimates; the Sign-Speak account shows the real charge.

## Limits

- It is turn-based, not simultaneous. Each turn waits for Sign-Speak to finish.
- The avatar is AI, not a human interpreter. No signer has checked its signing, and nobody approves the avatar's signing before it is shown.
- The relative score helps compare results. It does not tell you whether the text is right.
- Sign-Speak keeps deleted files for up to 14 days and job results for 30 days. Its terms let it use content to train its models.
- Both pages must be on the computer that runs the server.
- Stage 5 is still the prerecorded fallback and is linked from both pages. Set `KOEHASHI_STAGE5_URL` if it runs elsewhere than `http://localhost:8080/stage-5`.

## Tests

```
python -m unittest harness.test_stage8
python harness/stage8.py
```

They run offline with a made-up key. The second command drives both pages in Edge or Chrome with a fake camera and microphone; the first one includes it.
