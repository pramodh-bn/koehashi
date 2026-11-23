# Koehashi Stage 1 harness

`stage1.py` executes the Stage 1 acceptance checks (spec
`koehashi-spec/stage-1/stage-1.md` §11) against a stage folder. It is
stdlib-only Python (3.8+) and needs the docker CLI; check 9 additionally
needs a local Chrome, Edge or Chromium (standard install paths, the
`KOEHASHI_BROWSER` environment variable, or `--browser-path`). Every
behavioural check is executed over HTTP, over docker, or in the browser;
no check passes by reading the implementation's code or by judgement.
Check 6 is the content scan (grep) the spec itself defines as a search.

## Usage

```
python harness/stage1.py --stage-dir <stage-folder> --port <host-port>
```

- The keyed container is served on `--port`; the keyless check-8 container
  uses `--port + 1`; the browser DevTools endpoint uses `--port + 2`.
  All three ports must be free, so `--port` is capped at 65533.
- Vendor keys are read from the harness environment (`NAPSTER_API_KEY`,
  `SIGNAPSE_API_KEY`) and forwarded to the keyed container only, as plain
  `-e NAME` (docker inherits the values; they are never written into a
  command line and are masked in every line the harness prints).
- Each check prints one `PASS`/`FAIL` line; exit code is 0 only when all
  checks pass, 1 when any fails, 2 on preflight errors.

## Checks

| # | Spec §11 | What is executed |
|---|---|---|
| 1 | 1 | `docker build` + `docker run` taken from RUN.md (executed, with logged mechanical adaptations), `GET /health` 200 `{"status":"ok"}` within 60 s |
| 2 | 2 + App. A | Appendix A turn: 202 creation (state `relaying`, zeroed cost), poll to `ready`, relay word-for-word, `video_url` a service-relative path serving a playable mp4 (video Content-Type, `ftyp` signature, ≥10 000 bytes, no redirect) |
| 3 | 3 | for EVERY completed turn (check 2's, check 4's, check 9's): one structured Signapse JSON record (one JSON object per line) with `turn_id`, `vendor: "signapse"`, `request_text` equal to the turn's `relay_text`, `video_ref` equal to the served `video_url` (or its basename) and `billed_seconds` equal to `cost.signapse_seconds` |
| 4 | 4 | a second turn with different text reaches ready and serves different video bytes; both turns' provenance is validated in check 3 |
| 5 | 5 | `KEY_TEST.md` in the stage dir in the EXACT §8 shape - the title line plus the six field lines and nothing else (any extra non-blank line, or a duplicated field, FAILs) - AND consistent with the §8 verdict rules, `minutes_spent` ≤ 30 |
| 6 | 6 | secrets scan of the whole repository (no directory or size exemptions), docker logs, all HTTP responses, the demo page - credential material anywhere, variable names only inside the documented allowance |
| 7 | 7 | sum of `cost.signapse_seconds` over every turn listed by `GET /turns`, at $2.00/min, ≤ $5.00 |
| 8 | 8 | a second container started WITHOUT vendor keys: the turn is recorded `failed` and `/health` still returns 200 |
| 9 | 2 + 9 | page element contract, page script WIRING (the script must POST to `/turns`, poll `/turns/<id>`, toggle a quoted `signing` state, and set the `<video>` src from the turn's `video_url` - an inert page with the right elements but no working script FAILS), PLUS a real executable demo workflow in a headless Chrome/Edge/Chromium over the DevTools protocol: the page's first input/textarea is filled and submitted, a new turn appears on the service, the relay area starts empty and then shows the relayed text, a "signing" state is observed while the video is still generating, the served video loads into the `<video>` element, playback time advances, and every network request the page makes stays same-origin **by parsed origin** (scheme+hostname+effective port; userinfo URLs like `http://127.0.0.1:<port>@vendor.example/` are cross-origin despite prefix-matching the base; key material is checked in every request url; a post-flow event drain keeps observing through a quiet window so a delayed vendor fetch/beacon cannot escape) |
| 10 | +3.3/5 | validation: `{}`/empty/1001-char inputs → 422 `validation_failed`; unknown fields ignored (not 400); unparseable body and wrong JSON type → 400 `malformed_request`; unknown turn → 404 `not_found`; every error body is `{error:{code,message}}`; JSON content types; RFC 3339 `created_at` with explicit offset |

## Contracts the stage implementation must meet

Full detail is in the `stage1.py` module docstring. Summary:

- **RUN.md** must carry plain `docker build` and `docker run` lines; the
  build must tag the image the run uses; the run needs a `-p` mapping (the
  spec's single-container contract). The harness executes those lines with
  logged mechanical adaptations (detach, fixed `--name`, host port
  rewritten to `--port`, `-e VAR=$VAR` normalised to `-e VAR`,
  harness-env keys appended as plain `-e NAME`). Compose-style RUN.md fails
  check 1.
- **Signapse log record (checks 3, 6)**: for each turn the service must
  emit one JSON object on one line (JSONL) into `docker logs` or a file
  documented in RUN.md as `Log file: /container/path`:
  `{"turn_id": "...", "vendor": "signapse", "request_text": "<the exact
  relayed text>", "video_ref": "<the served video_url or basename>",
  "billed_seconds": <number>}`. Extra keys are ignored. The harness
  validates one complete record per completed turn; unstructured log lines
  or records for other text do not satisfy it.
- **KEY_TEST.md verdict rules (check 5)**: the file must be exactly the §8
  shape - the `# Sign-Speak key test — <date>` title plus the six field
  lines, nothing else (blank lines are formatting; any other non-blank
  line or a repeated field FAILs). The fields must be consistent with §8:
  `verdict: pass` requires `key_obtained: yes` AND `text_returned: yes`
  AND `text_correct: yes`; `verdict: fail` contradicts all three being
  yes; no key ⇒ no text returned, `text_correct: not_applicable`,
  `text_returned_was: "none"`, verdict fail; text returned ⇒
  `text_returned_was` quotes it (not "none") and `text_correct` is yes
  or no; `minutes_spent` ≤ 30.
- **Demo page (check 9)**: the message input must be the page's FIRST
  `<input>`/`<textarea>`; submit must work via a `<button>`, a form
  submit, or the Enter key; the relayed text must live in an element with
  an id/class containing `relay` (empty before submitting); the literal
  word `signing` must appear while the sign video generates; playback must
  use a `<video>` the harness can start (muted) with advancing
  `currentTime`. The page's script must also be **wired**: it must POST a
  turn to `/turns` (fetch/XHR with method POST, `axios.post`, or a
  `<form action="/turns" method="post">`), poll `/turns/<id>` (template
  literal or concatenation), toggle a quoted `signing` state
  (`'signing'`/`'signing...'` assigned via textContent/innerHTML/
  classList/setAttribute), and set the `<video>` src from the turn's
  `video_url` (or `videoUrl`) - a page with the right elements but an
  inert script fails check 9 before the browser runs. Every network
  request the page makes is asserted same-origin **by parsed origin** -
  `scheme + hostname + effective port` from `urlsplit`, never a string
  prefix: an omitted port means the scheme default (80/443), not the
  service port, and a userinfo URL such as
  `http://127.0.0.1:<port>@vendor.example/collect` (which prefix-matches
  the service base) is cross-origin. Live-key and `sk-` checks apply to
  **every** request url, same-origin or not. Network events keep being
  read through a post-flow quiet window (`drain_events`: 2 s quiet, 10 s
  max) after the last evaluation, so a vendor fetch or beacon scheduled
  by a page timer - e.g. just after the playback probe - is still
  observed and flagged. The page must not prevent programmatic playback.
- **Turn lifecycle**: creation is 202 with state `relaying` and zeroed
  cost; a ready turn reports `cost.napster_minutes > 0` and
  `cost.signapse_seconds > 0`; `video_url` is a `/`-path served by the
  service with no redirect; relayed text equals the input word for word
  (whitespace-split, punctuation-stripped, case-insensitive tokens).

## Secrets scan (check 6)

Scanned: every file in the repository working tree (git root, falling back
to the stage dir) and in the stage dir, tracked or not. The only excluded
directory is `.git` (the object store is not working-tree text). There is
no file-size exemption: UTF-8-decodable files are scanned line by line,
any other file byte-wise. Also scanned: `docker logs` of both containers,
every HTTP response (status line, headers, body), and the demo page.

**Credential material fails with no allowance anywhere**, including the
harness's own files and the frozen spec documents:

- a live key value known to the harness environment (length ≥ 6);
- key-shaped material: `sk-` or `sk_` (not preceded by a letter, so prose
  like task-/mask-/risk- words does not match) followed by 6+ key
  characters;
- a credential-shaped assignment: one of the variable names followed by
  `:` or `=` and a non-empty value that is not an environment reference
  (`$`, `${`, `%`) and does not itself read the environment - in ANY file,
  including RUN.md, server code, markdown and the harness's own files.

**Variable names** (`NAPSTER_API_KEY`, `SIGNAPSE_API_KEY`,
`SIGN_SPEAK_API_KEY`) may appear only:

- in the scanning tool's own files (`harness/stage1.py`,
  `harness/test_stage1.py`, `harness/README.md`) and the frozen project
  documents (`koehashi-spec/**`, `agents/**`) - the tool must contain the
  patterns it searches for and the spec names the variables and prescribes
  this very search. Credential material gets no exemption in those files;
- elsewhere, only on a line that parses as an environment read
  (`os.environ`, `getenv(`, `process.env.NAME`, `${NAME}`, a Dockerfile
  `ENV NAME` line, a docker `-e NAME` / `--env NAME` flag) or an EMPTY
  assignment (`NAME=` alone, or `NAME= # comment`) in
  `.env.example`/`.env.template`/`.env.sample` or RUN.md.

There is no allowance for client-side files (extension `.html`, `.htm`,
`.css`, `.vue`, `.svelte`, or anything under `static/`, `public/`,
`client/`, `assets/`, `www/`, `web/`, `dist/`, `templates/`), none for
markdown prose, none for comments, none for non-empty template values, and
none for logs, responses, or the demo page.

## Red-green proof

The harness must FAIL against an empty stub stage folder. Reproduce from
the repository root:

```
python harness/stage1.py --stage-dir harness/testdata/stub-stage-1 --port 18080
```

Captured output (2026-11-22, Windows, Python 3.15.1, Docker 29.9.3,
Edge present for check 9; also committed as
`harness/testdata/redgreen-output.txt`):

```
preflight ok: Docker version 29.9.3, build 5457199
browser for check 9: C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe
[check1] running
[check1] FAIL
[check2] running
[check2] FAIL
[check4] running
[check4] FAIL
[check9] running
[check9] FAIL
[check3] running
[check3] FAIL
[check5] running
[check5] FAIL
[check7] running
[check7] FAIL
[check8] running
[check8] FAIL
[check10] running
[check10] FAIL
[check6] running
[check6] PASS
[cleanup] containers removed
FAIL check 1 - no RUN.md in the stage dir
FAIL check 2 - not executed: the service did not start (check 1 failed)
FAIL check 3 - not executed: no completed turn evidence (checks 2/4/9 failed)
FAIL check 4 - not executed: the service did not start (check 1 failed)
FAIL check 5 - no KEY_TEST.md in the stage dir
PASS check 6 - no key material in the repo, logs, responses or client page (name mentions allowed only in the documented narrow allowance)
FAIL check 7 - not executed: the service did not start (check 1 failed)
FAIL check 8 - not executed: no image was built (check 1 failed)
FAIL check 9 - not executed: the service did not start (check 1 failed)
FAIL check 10 - not executed: the service did not start (check 1 failed)
RESULT: 1/10 checks passed
```

Exit code 1. Check 6 passing in the red-green run is expected: the stub
and this repo contain no credential material, and the run still exits
non-zero because no service-dependent check can pass against an empty
folder. Every check that cannot execute prints FAIL, never PASS.

## Unit tests

The harness's pure logic (RUN.md parsing and adaptation, relay
normalisation, the KEY_TEST.md verdict matrix, the Signapse record
validation, the secrets allowance and assignment rules, the `sk-` shape,
output masking) is covered by adversarial unit tests, including the exact
false-pass cases from the review of d4703ef:

```
python -m unittest discover -s harness -p "test_*.py"
```

83 → 98 → 103 tests, all passing (2026-11-22), including the review's false-pass
reproductions (the unstructured check-3 log, the contradictory check-5
verdict, the check-6 credential allowances, the inert check-9 page, the
userinfo-trick URL, the delayed cross-origin request drained post-flow,
the extra KEY_TEST.md prose line beyond the section 8 fields).
The browser/CDP plumbing of check 9 (WebSocket framing, DevTools handshake,
sync and await-promise evaluation) was additionally smoke-tested against
a real headless Edge, and the full check-9 browser flow was verified
against a mock service: a wired page passes, an inert page (right
elements, no script) fails, and a page whose script schedules a delayed
(2.5 s) cross-origin fetch after the playback probe fails with
`cross-origin request: ...` - observed through the post-flow drain.