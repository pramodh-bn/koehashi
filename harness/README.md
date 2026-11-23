# Koehashi Stage 1 harness

`stage1.py` executes the Stage 1 acceptance checks (spec
`koehashi-spec/stage-1/stage-1.md` §11) against a stage folder. It is
stdlib-only Python (3.8+) and needs the docker CLI. Every behavioural check
is executed over HTTP or over docker; no check passes by reading the
implementation's code or by judgement. Check 6 is the content scan (grep) the
spec itself defines as a search.

## Usage

```
python harness/stage1.py --stage-dir <stage-folder> --port <host-port>
```

- The keyed container is reached on `--port`; the keyless check-8 container
  uses `--port + 1`.
- Vendor keys are read from the harness environment (`NAPSTER_API_KEY`,
  `SIGNAPSE_API_KEY`) and forwarded to the keyed container only, as plain
  `-e NAME` (docker inherits the values; they are never written into a
  command line and are masked in every line the harness prints).
- Each check prints one `PASS`/`FAIL` line; exit code is 0 only when all
  checks pass, 1 when any fails, 2 on preflight errors.

## Checks

| # | Spec §11 | What is executed |
|---|---|---|
| 1 | 1 | `docker build` + `docker run` from RUN.md, `GET /health` 200 with `{"status":"ok"}` within 60 s |
| 2 | 2 + App. A | Appendix A turn: 202 creation (state `relaying`, zeroed cost), poll to `ready`, relay word-for-word, `video_url` serves an mp4 (video Content-Type, `ftyp` signature, ≥10 000 bytes, no redirect) |
| 3 | 3 | turn log (docker logs + RUN.md `Log file:` paths) holds, on a turn-id line: the exact relay_text, a video reference, the billed seconds matching `cost.signapse_seconds` |
| 4 | 4 | a second turn with different text reaches ready and serves different video bytes |
| 5 | 5 | `KEY_TEST.md` in the stage dir in §8 format, `minutes_spent` ≤ 30 |
| 6 | 6 | secrets scan of repo + logs + responses + demo page (allowance below) |
| 7 | 7 | sum of `cost.signapse_seconds` over every turn listed by `GET /turns`, at $2.00/min, ≤ $5.00 |
| 8 | 8 | a second container started WITHOUT vendor keys: turn recorded `failed`, `/health` still 200 |
| 9 | 9 | `GET /` page: `<input>`/`<textarea>`, id/class containing `relay`, the word `signing`, a `<video>` element, no key material |
| 10 | +3.3/5 | validation: `{}`/empty/1001-char inputs → 422 `validation_failed`; unknown fields ignored (not 400); unparseable body and wrong JSON type → 400 `malformed_request`; unknown turn → 404 `not_found`; every error body is `{error:{code,message}}`; JSON content types; RFC 3339 `created_at` with explicit offset |

## Contracts the stage implementation must meet

Full detail is in the `stage1.py` module docstring. Summary:

- **RUN.md** must carry plain `docker build` and `docker run` lines; the
  build must tag the image the run uses; the run needs a `-p` mapping (the
  spec's single-container contract). The harness executes those lines with
  logged mechanical adaptations (detach, fixed `--name`, host port rewritten
  to `--port`, `-e VAR=$VAR` normalised to `-e VAR`, harness-env keys
  appended as plain `-e NAME`). Compose-style RUN.md fails check 1.
- **Log evidence**: write each turn's Signapse record (request text, video
  reference, billed seconds) to stdout (docker logs) or to a file documented
  in RUN.md as `Log file: /container/path`, on a line carrying the `turn_id`.
- **Demo page**: an id/class containing `relay` marks the relayed-text
  element; the word `signing` must appear; `<input>`/`<textarea>` and
  `<video>` elements are required.
- **Turn lifecycle**: creation is 202 with state `relaying` and zeroed cost;
  a ready turn reports `cost.napster_minutes > 0` and
  `cost.signapse_seconds > 0`; `video_url` is a `/`-path served by the
  service with no redirect.

## Secrets scan allowance (check 6)

Scanned: all text files of the repo (git toplevel, falling back to the stage
dir) and stage dir, `docker logs` of both containers, every HTTP response
(status line, headers, body; binary bodies skipped), and the demo page.
Skipped: binary files, files > 5 MB, and the `.git`, `harness`,
`koehashi-spec`, `agents`, `node_modules`, `__pycache__`, `.venv`, `venv`
directories (`harness` contains the patterns it scans for; the spec and
agent documents are frozen text that quotes the rule and names the
variables).

Fails with no allowance: `sk-` followed by 8+ key characters; any live key
value known to the harness environment.

The environment variable names `NAPSTER_API_KEY`, `SIGNAPSE_API_KEY`,
`SIGN_SPEAK_API_KEY` may appear only in: RUN.md (any line); `.env.example`/
`.env.template`/`.env.sample` as `NAME=` with an empty value; server-side
files on env-reading lines (`environ`, `getenv`, `process.env`, `${`,
`--env`, `-e `, `env_file`, `environment`, or the word `env`, which covers
Dockerfile `ENV`) or on comment lines. No allowance for client-side files
(under `static/`, `public/`, `client/`, `assets/`, `www/`, `web/`, `dist/`,
`templates/`, or `.html`/`.htm`/`.css`/`.vue`/`.svelte`), markdown files
(other than RUN.md), logs, responses, or the demo page.

## Red-green proof

The harness must FAIL against an empty stub stage folder. Reproduce from the
repository root:

```
python harness/stage1.py --stage-dir harness/testdata/stub-stage-1 --port 18080
```

Captured output (2026-11-22, Windows, Python 3.15.1, Docker 29.9.3; also
committed as `harness/testdata/redgreen-output.txt`):

```
preflight ok: Docker version 29.9.3, build 5457199
[check1] running
[check1] FAIL
[check2] running
[check2] FAIL
[check3] running
[check3] FAIL
[check4] running
[check4] FAIL
[check5] running
[check5] FAIL
[check7] running
[check7] FAIL
[check8] running
[check8] FAIL
[check9] running
[check9] FAIL
[check10] running
[check10] FAIL
[check6] running
[check6] PASS
[cleanup] containers removed
FAIL check 1 - no RUN.md in the stage dir
FAIL check 2 - not executed: the service did not start (check 1 failed)
FAIL check 3 - not executed: no Appendix A turn evidence (check 2 failed)
FAIL check 4 - not executed: the service did not start (check 1 failed)
FAIL check 5 - no KEY_TEST.md in the stage dir
PASS check 6 - no key material in repo, logs, responses or client page
FAIL check 7 - not executed: the service did not start (check 1 failed)
FAIL check 8 - not executed: no image was built (check 1 failed)
FAIL check 9 - not executed: the service did not start (check 1 failed)
FAIL check 10 - not executed: the service did not start (check 1 failed)
RESULT: 1/10 checks passed
```

Exit code 1. Check 6 passing in the red-green run is expected: the stub and
the repo contain no secret material, and the harness still exits non-zero
because the service-dependent checks cannot pass against an empty folder.
Every check that cannot execute prints FAIL, never PASS.

## Unit tests

The harness's pure logic (RUN.md parsing and adaptation, relay
normalisation, KEY_TEST.md format, secrets allowance, `sk-` pattern,
masking) is covered by unit tests:

```
python -m unittest discover -s harness -p "test_*.py"
```

37 tests, all passing (2026-11-22).
