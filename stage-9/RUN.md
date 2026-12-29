# Stage 9: what does IRIS 5 read in a video file?

New for the IRIS 5 Hackathon. One command sends one short signing clip to IRIS 5 and prints exactly the text that comes back.

**Status: six live clips were sent on 2026-12-29, with a mixed result.** Each was sent once. All runs finished, all uploads were deleted, and the estimated cost was about $0.07 in total.

| Clip | Claimed meaning | IRIS 5 returned | Compared | Relative score |
| --- | --- | --- | --- | --- |
| Demo 1 | How are you | How are you? | Right | 0.916 |
| Demo 2 | I am hungry can you give me food please | I'm hungry. Can you give me some food, please? | Right, other words | 0.969 |
| Demo 3 | How do I get to the store from here | How do I get to the store from here? | Right | 0.989 |
| Commons 1 | BOOK. B-O-O-K. My daughter and I read everyday together. BOOK. | Book Every day, my daughter and I read a book. | Mostly right: "together" and the spelled B-O-O-K are missing, and the last 4 seconds gave nothing | 0.985 |
| Commons 2 | hello | Hello! Hello! | Right, but returned twice | 0.973 |
| Commons 3 | about | No text | Missed; still billed | None |

- **The three demo clips are weak evidence.** They appear to be Sign-Speak's own demo videos, because the signer's shirt has its logo, and IRIS 5 may have been trained on similar ones.
- **The three Commons clips show three other signers.** In the one that was missed, the signer's face is mostly out of the picture. Whether that is the reason is unknown.
- **The relative score does not say how correct or complete the text is.** Commons 1 scored 0.985 with parts missing. That is why the signer must approve the text before anyone relies on it.
- Six clips do not measure how well IRIS 5 understands signing. The claimed meanings come from file names and descriptions, and nobody fluent has checked the comparison.

Before showing a clip anywhere:

- Demo clips: confirm their source and license first.
- Commons clips: name the author and license, and say that the clip was converted. They are "ASL BOOK" by Richard Goodrow (CC BY 3.0), "Hello1" by E5SUON (CC BY-SA 3.0) and "About- General sign" by Underresearched (CC BY-SA 3.0), all from Wikimedia Commons.
- ASL-LEX clips may not be sent or shown without permission. Its website says "The sign reference videos are © ASL-LEX.org."

## Run it

You need Python 3 and should have [ffmpeg](https://ffmpeg.org). Without ffmpeg, only MP4 clips work, and everything stored in them is sent.

```
python stage-9/translate_clip.py CLIP.mp4
```

This is mock mode. A stand-in on this computer plays Sign-Speak; the clip is checked but not read, the text is a labeled sample, and nothing is charged.

| Option | Meaning |
| --- | --- |
| `--live` | Send the clip to the real Sign-Speak API. Uses credit. |
| `--out FOLDER` | New folder for `record.json`. The default is a dated folder in `stage-9/runs/`, which git ignores. |
| `--note "..."` | What the clip is said to mean, its source and its license. At most 500 characters. Saved in the record beside the IRIS 5 text and never sent. |

## Which clips may be sent

- Only clips you are allowed to send to Sign-Speak: public domain, a license that permits it (such as Creative Commons), or the creator's permission. Being able to download a video is not permission.
- No videos of people who have not agreed.
- Use clips of 5 to 15 seconds with one signer in view.
- Avoid captions or other text in the picture. IRIS 5 might use it, and the result would then say nothing about the signing.
- Do not add clips to this repository.

## Live mode

```
python stage-9/translate_clip.py CLIP.mp4 --live --note "Said to mean: ... Source: ... License: ..."
```

- One command sends one clip. It never starts again by itself.
- At the 2026-12-29 rate of $0.125 a minute, a 10-second clip costs about $0.02. The command prints an estimate before it sends the clip.
- IRIS 5 gets the video and nothing else: no hint, no note, and not the file name, which could give the answer away.
- Ctrl+C cancels the running job and deletes the uploaded clip.

The key is sent only to Sign-Speak and is never written to the screen or the record. The program looks for it in its own environment first and then, on Windows, in the saved User environment variables. Set `KOEHASHI_KEY_SOURCE=process` to ignore the saved one. Without a key, the command stops and sends nothing. The variable is:

```text
SIGN_SPEAK_API_KEY=
```

`SIGN_SPEAK_BASE_URL` may point to a test stub on this computer. Any other address is refused, and the key saved in Windows is never sent to a stub.

## What is checked before sending

- At most 60 seconds and 100 MB. If Sign-Speak then measures a longer clip, the command stops before the paid step.
- The type is recognized from the content, not from the file name. Empty, cut-off and non-video files are refused. Damage inside the picture data is not noticed here; Sign-Speak may then refuse the clip or read it wrongly.
- Only the picture is sent. Sound, subtitles, chapters, titles, locations and other stored information are left out. The picture of an MP4 file is copied unchanged; if that fails, it is converted. Your file is only read, never changed.
- MOV, 3GP, WebM, MKV and AVI files are converted to MP4. The command and the record say whether that was done. If it fails, the clip is refused.
- **Without ffmpeg**, an MP4 file is sent unchanged, with its sound and any title or location stored in it. The command shows a warning. Other types, and MP4 files that do not say how long they are, are refused.
- Closed captions stored inside the picture data itself are not removed.

Sign-Speak's documentation does not list the video formats it accepts. If it refuses a clip, the command shows its error code.

## The result

The text is shown as IRIS 5 returned it, right or wrong. Nothing is corrected, and your note never replaces it. Line breaks and invisible characters are shown as spaces on the screen; the record has the exact text. The relative score comes from Sign-Speak and does not tell you whether the text is right.

`record.json` is updated during the run. It holds the clip's name, size, length and SHA-256 checksum, your note, the text and its segments, HTTP and job statuses, job and file ids, times, billed seconds, estimated cost, errors and the deletion result. It never holds the video, the key, links or Sign-Speak's error text. Costs are estimates; the Sign-Speak account shows the real charge.

## When something goes wrong

- The command names the step that failed. No text is filled in.
- Busy replies (429, 503) are tried at most 3 times. Lost answers and error 500 are repeated only for requests that cannot create or bill anything twice. Other refusals are not repeated.
- An upload gets 60 seconds to become ready and a job gets 5 minutes. A job that takes longer is canceled; work already done may be billed.
- The uploaded clip is deleted at the end, also after a failure. If that cannot be confirmed, the command shows a warning with the file id. If the program is killed, the id is in `record.json`.
- The exit code is 0 only when IRIS 5 finished and the uploaded clip was deleted. It is 2 when nothing was sent because of the options, the clip or a missing key, and 1 otherwise.

## Limits

- Sign-Speak keeps deleted files for up to 14 days and job results for 30 days.
- A few clips show what IRIS 5 returned for those clips. They do not measure how well it understands signing.

## Tests

```
python -m unittest harness.test_stage9
```

They run offline with a made-up key. The conversion tests need ffmpeg and are skipped without it.
