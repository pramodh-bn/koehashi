"""Stage 5: scripted two-person conversation simulation (separate screen).

Served by server.py under /stage-5. Everything here is a PRE-RECORDED
simulation: the Deaf participant's input is a labeled sample clip whose
caption is supplied ground truth (see samples/manifest.json and
samples/PROVENANCE.md). Nothing here performs, or claims, live sign
recognition. The browser only talks to the same-origin /turns relay path;
no vendor is contacted from the page and no key reaches the client.
"""

import json
import os
import re

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# The sample media is NEVER committed or published. The service only references
# a local directory: KOEHASHI_SAMPLES_DIR (e.g. a read-only docker mount), else
# ./samples next to this file. On a clean checkout neither exists and the screen
# shows a clear "sample media missing" state. Only the metadata manifest ships.
SAMPLES_DIR = os.environ.get("KOEHASHI_SAMPLES_DIR") or os.path.join(BASE_DIR, "samples")
MANIFEST_PATH = os.path.join(BASE_DIR, "sample_manifest.json")

DISCLAIMER = ("Prerecorded simulation — captions are supplied ground truth, "
              "not live sign recognition.")


def load_manifest():
    with open(MANIFEST_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def public_manifest():
    """The manifest the browser sees: no filesystem paths, only same-origin
    video URLs, captions and provenance."""
    manifest = load_manifest()
    clips = []
    for clip in manifest["clips"]:
        clips.append({
            "id": clip["id"],
            "caption": clip["caption"],
            "variant": clip.get("variant"),
            "hearing_reply": clip["hearing_reply"],
            "file": clip["file"],
            "caption_source": clip["caption_source"],
            "caption_note": clip["caption_note"],
            "sha256": clip["sha256"],
            "duration_seconds": clip["duration_seconds"],
            "video_url": "/stage-5/samples/" + clip["id"],
            "media_available": _clip_path(clip["id"]) is not None,
        })
    return {
        "media_available": all(c["media_available"] for c in clips),
        "kind": manifest["kind"],
        "disclaimer": DISCLAIMER,
        "clips": clips,
        "excluded": manifest.get("excluded", []),
    }


def _clip_path(clip_id):
    for clip in load_manifest()["clips"]:
        if clip["id"] == clip_id:
            path = os.path.join(SAMPLES_DIR, clip["file"])
            if os.path.isfile(path):
                return path
    return None


_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _send_clip(handler, clip_id):
    path = _clip_path(clip_id)
    if not path:
        handler.send_error_json(404, "sample_media_missing", "Sample media is not present on this server (local-only, never published)")
        return
    size = os.path.getsize(path)
    start, end, status = 0, size - 1, 200
    match = _RANGE_RE.match(handler.headers.get("Range", "") or "")
    if match and (match.group(1) or match.group(2)):
        if match.group(1):
            start = int(match.group(1))
            if match.group(2):
                end = min(int(match.group(2)), size - 1)
        else:
            start = max(size - int(match.group(2)), 0)
        if start > end or start >= size:
            handler.send_response(416)
            handler.send_header("Content-Range", "bytes */%d" % size)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        status = 206
    length = end - start + 1
    handler.send_response(status)
    handler.send_header("Content-Type", "video/quicktime")
    handler.send_header("Content-Length", str(length))
    handler.send_header("Accept-Ranges", "bytes")
    if status == 206:
        handler.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
    handler.end_headers()
    with open(path, "rb") as fh:
        fh.seek(start)
        handler.wfile.write(fh.read(length))


def handle_get(handler, path):
    """Return True when the request was a Stage 5 route and was answered."""
    if path in ("/stage-5", "/stage-5/"):
        body = STAGE5_PAGE.encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True
    if path == "/stage-5/manifest":
        handler.send_json(200, public_manifest())
        return True
    match = re.match(r"^/stage-5/samples/([A-Za-z0-9_-]+)$", path)
    if match:
        _send_clip(handler, match.group(1))
        return True
    return False


STAGE5_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Koehashi — Scripted SignBridge Conversation</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 0; background: #f4f6f8; color: #1d2733; }
    header { background: #004085; color: #fff; padding: 12px 20px; }
    header a { color: #cfe3ff; font-size: 0.9em; }
    .notice { background: #fff3cd; border: 2px solid #b8860b; color: #5c4400; padding: 10px 20px; font-weight: 600; }
    main { max-width: 1100px; margin: 0 auto; padding: 16px; }
    .panels { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    .card { background: #fff; border: 1px solid #d7dde3; border-radius: 8px; padding: 14px; }
    .card h2 { margin: 0 0 8px; font-size: 1.05em; }
    video { width: 100%; background: #111; border-radius: 6px; max-height: 300px; }
    .meta { font-size: 0.82em; color: #51606f; margin-top: 6px; word-break: break-word; }
    .caption { font-size: 1.1em; font-weight: 600; margin: 8px 0; }
    .state { display: inline-block; padding: 2px 8px; border-radius: 10px; background: #e7ecf1; font-size: 0.85em; }
    .state.ready { background: #d4edda; color: #14643f; }
    .state.failed { background: #f8d7da; color: #8a1f1f; }
    .controls button { margin-right: 8px; padding: 8px 14px; font-size: 1em; }
    .relay-note { font-size: 0.85em; color: #51606f; }
    ol#clip-list { padding-left: 20px; margin: 0; }
    ol#clip-list li { margin: 4px 0; }
    ol#clip-list li.current { font-weight: 700; }
    ol#clip-list li.done { color: #14643f; }
    #sim-error { color: #8a1f1f; margin-top: 8px; }
  </style>
</head>
<body>
  <header>
    <h1 style="margin:0;font-size:1.25em">Scripted SignBridge Conversation</h1>
    <a href="/">&larr; Back to the relay call screen</a>
  </header>
  <div id="sim-disclaimer" class="notice">__DISCLAIMER__</div>
  <main>
    <p class="relay-note">Scripted, turn-based simulation. The Deaf participant's side plays a pre-recorded sample clip
      and uses its known caption as the input text. Napster is only the relay voice/face in the middle — not a
      conversation partner. Signapse then turns a fixed hearing reply into an ASL video. No sign recognition takes place on this screen.</p>

    <div class="card" style="margin-bottom:16px">
      <h2>Script</h2>
      <ol id="clip-list"></ol>
      <div class="controls" style="margin-top:10px">
        <button type="button" id="btn-run">Run this step</button>
        <button type="button" id="btn-next" disabled>Next step</button>
        <button type="button" id="btn-run-all">Run all steps (relay only, queued)</button>
        <button type="button" id="btn-reset">Reset</button>
        <span id="sim-progress" class="meta"></span>
      </div>
      <div id="sim-error"></div>
      <div class="meta" id="sim-queue"></div>
      <div class="meta" id="sim-run-all-summary"></div>
      <ol id="sim-queue-log" class="meta"></ol>
    </div>

    <div class="panels">
      <section class="card" id="deaf-panel">
        <h2>Deaf participant — pre-recorded ASL clip</h2>
        <video id="sim-video" controls playsinline muted></video>
        <div class="caption" id="sim-caption">(no step run yet)</div>
        <div class="meta" id="sim-provenance"></div>
        <h2 style="margin-top:14px">Hearing reply as ASL (Signapse)</h2>
        <video id="sim-sign-video" controls playsinline muted></video>
        <div class="meta">State: <span id="sim-reply-state" class="state">idle</span></div>
      </section>

      <section class="card" id="hearing-panel">
        <h2>Hearing participant — English output</h2>
        <div class="meta">Napster relay of the caption (state: <span id="sim-state" class="state">idle</span>)</div>
        <div class="caption" id="sim-relay-text">&nbsp;</div>
        <div class="meta" id="sim-match"></div>
        <h2 style="margin-top:14px">Scripted hearing reply (sent through /turns)</h2>
        <div class="caption" id="sim-reply-text">&nbsp;</div>
      </section>
    </div>
  </main>

  <script>
    const POLL_MS = 600;
    const MAX_POLLS = 200;
    let clips = [];
    let index = 0;
    let running = false;

    const $ = (id) => document.getElementById(id);
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

    // Honest queue status: while this service holds a turn back for relay capacity
    // (single-flight queue / Napster session cooldown) say so instead of "relaying".
    function waiting(turn) {
      return !!(turn.queue && (turn.queue.status === 'queued' || turn.queue.status === 'waiting_cooldown'));
    }

    function setState(el, state) {
      el.textContent = state;
      el.className = 'state' + (state === 'ready' ? ' ready' : (state === 'failed' ? ' failed' : ''));
    }

    function renderList() {
      const list = $('clip-list');
      list.textContent = '';
      clips.forEach((clip, i) => {
        const li = document.createElement('li');
        li.textContent = clip.caption + (clip.variant ? ' (' + clip.variant + ')' : '');
        if (i === index) li.className = 'current';
        if (i < index) li.className = 'done';
        list.appendChild(li);
      });
      $('sim-progress').textContent = 'Step ' + Math.min(index + 1, clips.length) + ' of ' + clips.length;
    }

    function resetPanels() {
      $('sim-video').removeAttribute('src');
      $('sim-sign-video').removeAttribute('src');
      $('sim-caption').textContent = '(no step run yet)';
      $('sim-provenance').textContent = '';
      $('sim-relay-text').textContent = '\\u00a0';
      $('sim-match').textContent = '';
      $('sim-reply-text').textContent = '\\u00a0';
      $('sim-error').textContent = '';
      setState($('sim-state'), 'idle');
      setState($('sim-reply-state'), 'idle');
    }

    async function postTurn(text) {
      const res = await fetch('/turns', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ input: text }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok || !body.turn_id) {
        const msg = (body && body.error && body.error.message) || ('HTTP ' + res.status);
        throw new Error('relay request failed: ' + msg);
      }
      return body.turn_id;
    }

    async function pollTurn(turnId, stateEl, until) {
      for (let i = 0; i < MAX_POLLS; i++) {
        const res = await fetch('/turns/' + turnId);
        const turn = await res.json();
        setState(stateEl, waiting(turn) ? 'queued' : turn.state);
        $('sim-queue').textContent = waiting(turn) ? turn.queue.message : '';
        if (until(turn)) return turn;
        if (turn.state === 'failed') return turn;
        await sleep(POLL_MS);
      }
      throw new Error('timed out waiting for turn ' + turnId);
    }

    async function runStep() {
      if (running || index >= clips.length) return;
      running = true;
      $('btn-run').disabled = true;
      $('btn-next').disabled = true;
      resetPanels();
      const clip = clips[index];
      try {
        // 1. Deaf side: play the pre-recorded clip, show its supplied caption.
        const video = $('sim-video');
        video.src = clip.video_url;
        video.play().catch(() => {});
        $('sim-caption').textContent = clip.caption;
        $('sim-provenance').textContent =
          'Pre-recorded sample: ' + clip.file + ' | caption source: ' + clip.caption_source +
          ' | sha256 ' + clip.sha256.slice(0, 12) + '\\u2026 | ' + clip.caption_note;

        // 2. Caption -> existing relay path (Napster), unchanged.
        const relayId = await postTurn(clip.caption);
        const relayed = await pollTurn(relayId, $('sim-state'),
          (t) => t.relay_text !== null && t.relay_text !== undefined);
        if (relayed.relay_text === null || relayed.relay_text === undefined) {
          throw new Error('the relay did not return text (state: ' + relayed.state + ')');
        }
        $('sim-relay-text').textContent = relayed.relay_text;
        const exact = relayed.relay_text === clip.caption;
        $('sim-match').textContent = exact
          ? 'Word-for-word: relay text matches the supplied caption exactly.'
          : 'Relay text differs from the supplied caption.';

        // 3. Scripted hearing reply -> existing /turns -> Signapse ASL video.
        $('sim-reply-text').textContent = clip.hearing_reply;
        const replyId = await postTurn(clip.hearing_reply);
        const reply = await pollTurn(replyId, $('sim-reply-state'),
          (t) => t.state === 'ready');
        if (reply.state === 'ready' && reply.sign && reply.sign.video_url) {
          const sv = $('sim-sign-video');
          sv.src = reply.sign.video_url;
          sv.play().catch(() => {});
        } else {
          throw new Error('the hearing reply could not be signed (state: ' + reply.state + ')');
        }
        $('btn-next').disabled = index >= clips.length - 1;
      } catch (err) {
        $('sim-error').textContent = 'Step failed: ' + String((err && err.message) || err);
        $('btn-next').disabled = index >= clips.length - 1;
      } finally {
        running = false;
        $('btn-run').disabled = false;
      }
    }

    // Submit every step's relay request back to back, in step order, without
    // waiting for any relay to finish. The service queues them by arrival
    // (single-flight) instead of rejecting with 409/429, so each submission is
    // awaited before the next one: concurrent POSTs could arrive out of order.
    async function runAll() {
      if (running || !clips.length) return;
      running = true;
      ['btn-run', 'btn-next', 'btn-run-all'].forEach((id) => { $(id).disabled = true; });
      resetPanels();
      const log = $('sim-queue-log');
      log.textContent = '';
      const lines = clips.map((clip, i) => {
        const li = document.createElement('li');
        li.id = 'q-' + i;
        li.textContent = clip.caption + ' — submitting…';
        log.appendChild(li);
        return li;
      });
      const statuses = [];
      try {
        const ids = [];
        for (let i = 0; i < clips.length; i++) {
          const res = await fetch('/turns', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ input: clips[i].caption }),
          });
          statuses.push(res.status);
          const body = await res.json().catch(() => ({}));
          if (!res.ok || !body.turn_id) throw new Error('step ' + (i + 1) + ' was refused: HTTP ' + res.status);
          ids.push(body.turn_id);
        }
        const done = new Array(clips.length).fill(false);
        let exact = 0;
        let inOrder = true;
        for (let tick = 0; tick < MAX_POLLS * 4 && done.some((d) => !d); tick++) {
          // Last step first: an earlier step is always read after a later one, so
          // "later done, earlier not done" is a real order violation and never
          // an artefact of a step finishing between two reads.
          for (let i = clips.length - 1; i >= 0; i--) {
            if (done[i]) continue;
            const turn = await (await fetch('/turns/' + ids[i])).json();
            if (waiting(turn)) {
              lines[i].textContent = clips[i].caption + ' — queued: ' + turn.queue.message;
            } else if (turn.relay_text !== null && turn.relay_text !== undefined) {
              const ok = turn.relay_text === clips[i].caption;
              if (ok) exact += 1;
              lines[i].textContent = clips[i].caption + ' — relayed: ' + turn.relay_text +
                (ok ? ' (word-for-word)' : ' (differs)');
              done[i] = true;
            } else if (turn.state === 'failed') {
              lines[i].textContent = clips[i].caption + ' — failed (vendor error; not a local queue rejection)';
              done[i] = true;
            } else {
              lines[i].textContent = clips[i].caption + ' — ' + turn.state;
            }
          }
          if (done.lastIndexOf(true) > done.indexOf(false) && done.includes(false)) inOrder = false;
          if (done.some((d) => !d)) await sleep(POLL_MS);
        }
        const accepted = statuses.filter((s) => s === 202).length;
        $('sim-run-all-summary').textContent = 'Accepted ' + accepted + '/' + clips.length +
          ' with HTTP 202 (none refused locally); relayed in order: ' + (inOrder ? 'yes' : 'no') +
          '; word-for-word ' + exact + '/' + clips.length + '.';
      } catch (err) {
        $('sim-error').textContent = 'Run-all failed: ' + String((err && err.message) || err);
      } finally {
        running = false;
        ['btn-run', 'btn-run-all'].forEach((id) => { $(id).disabled = false; });
      }
    }

    function nextStep() {
      if (running || index >= clips.length - 1) return;
      index += 1;
      resetPanels();
      renderList();
      $('btn-next').disabled = true;
    }

    function resetAll() {
      if (running) return;
      index = 0;
      resetPanels();
      renderList();
      $('btn-next').disabled = true;
    }

    $('btn-run').addEventListener('click', runStep);
    $('btn-run-all').addEventListener('click', runAll);
    $('btn-next').addEventListener('click', nextStep);
    $('btn-reset').addEventListener('click', resetAll);

    fetch('/stage-5/manifest').then((r) => r.json()).then((m) => {
      clips = m.clips;
      renderList();
      if (!m.media_available) {
        $('sim-error').textContent = 'Sample media missing: the pre-recorded clips are local-only and are not ' +
          'published with the repository. Mount them (see RUN.md) to run the simulation.';
        $('btn-run').disabled = true;
        $('btn-run-all').disabled = true;
      }
    }).catch((err) => {
      $('sim-error').textContent = 'Could not load the sample manifest: ' + String(err);
    });
  </script>
</body>
</html>
""".replace("__DISCLAIMER__", DISCLAIMER)
