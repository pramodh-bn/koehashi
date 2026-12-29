# Stage 7: Sign-Speak round trip

New for the IRIS 5 Hackathon. One command sends one made-up sentence through every Sign-Speak service the project plans to use:

1. The sentence is turned into speech (`POST /v1/audio/speech`).
2. The speech is turned back into text (`asr.1`).
3. An AI avatar signs that text (`slg.3.md`).
4. IRIS 5 reads the avatar video (`iris.5.glance`).

Each step gets only what the step before it produced. IRIS 5 is sent the video and nothing else: no text, hint or metadata.

**Status: tested offline only. No live run has been made.**

## Run it

You need Python 3 and nothing else.

```
python stage-7/roundtrip.py
```

This is mock mode. A stand-in on this computer plays Sign-Speak; nothing is recognized or signed, and nothing is charged. The command prints the result and the location of `index.html`, which shows the whole chain.

| Option | Meaning |
| --- | --- |
| `--text "..."` | Sentence to send, 1 to 200 characters. Use made-up content only, no personal information. |
| `--out FOLDER` | New folder for the results. The default is a dated folder in `stage-7/runs/`, which git ignores. |
| `--live` | Call the real Sign-Speak API. Uses credit. |

## Live mode

```
python stage-7/roundtrip.py --live
```

- One command runs one chain. It never starts again by itself.
- `SIGN_SPEAK_BASE_URL` may point to a test stub on this computer. Any other address is refused, and the key saved in Windows is never sent to a stub.
- At the 2026-12-29 rates, a sentence that takes 5 seconds to say and 10 seconds to sign costs about $0.09. The avatar is most of it.
- Ctrl+C cancels the running job and deletes the uploaded files.

The key is sent only to Sign-Speak and is never written to the page or the record. The program looks for it in its own environment first and then, on Windows, in the saved User environment variables. Set `KOEHASHI_KEY_SOURCE=process` to ignore the saved one. Without a key, the command stops and sends nothing. The variable is:

```text
SIGN_SPEAK_API_KEY=
```

## What is saved

`record.json` is updated during the run. It holds the three texts, and for each step the times, HTTP and job statuses, job and file ids, billed seconds, estimated cost and errors. The audio and video are saved beside it. The key, the temporary download link and Sign-Speak's error text are never saved.

Speech has no usage figure in the API reply, so its billed seconds are the audio length that Sign-Speak measures after the upload. Costs are estimates; the Sign-Speak account shows the real charge.

## When something goes wrong

- The chain stops at the first failed step, and later steps are marked "not run". No text is filled in.
- Busy replies (429, 503) are tried at most 3 times. Lost answers and error 500 are repeated only for requests that cannot create or bill anything twice. Other refusals are not repeated.
- A file gets 60 seconds to become ready and a job gets 5 minutes. A job that takes longer is canceled; work already done may be billed.
- Both uploaded files are deleted at the end, also after a failure. If that cannot be confirmed, the page and the command show a warning.
- The exit code is 0 only when every step finished and every uploaded file was deleted.

If the program is killed, the ids of files still to delete are in `record.json`.

## Limits

- Sign-Speak keeps deleted files for up to 14 days, and job results, including the avatar video it made, for 30 days.
- One sentence signed by an avatar says nothing about how well IRIS 5 understands Deaf people. No signer has checked the avatar's signing.

## Tests

```
python -m unittest harness.test_stage7
```

They run offline with a made-up key. One test opens the result page in Edge or Chrome, and is skipped if neither is installed.
