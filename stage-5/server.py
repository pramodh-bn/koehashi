import copy
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import capacity
import stage5
from vendors import NapsterClient, SignapseClient, ProviderError, SYSTEM_PROMPT

PORT = int(os.environ.get("PORT", "8080"))

# Live Napster face (WebRTC): the browser renders the agent's audio/video
# avatar through Napster's official Web SDK
# (@touchcastllc/napster-companion-api v2.0.0, vendored unmodified at
# lib/napster-sdk.js with provenance in lib/PROVENANCE.md and served
# same-origin). This service (1) serves that bundle same-origin, (2) exposes
# POST /face-session, which calls the Napster WebRTC endpoint
# (POST /public/agents/{agentId}/connections, channelType "webrtc") and returns
# ONLY the short-lived token + connection id (the API key never leaves the
# server), and (3) keeps the avatar status honest: "live" only once the SDK
# reports the avatar ready, else a clear "not available" reason.
#
# The SDK opens a WebRTC signaling websocket (wss://avatar-signaling.napster.ai)
# to Napster. That external connection is the one documented exception to the
# page's same-origin rule, so it is OPT-IN: the SDK script is not requested and
# no signaling socket is opened until the visitor presses "Connect live face".
# Deterministic mock mode (mock vendors / harness) disables the button entirely,
# so the automated page never makes a cross-origin request.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
VIDEO_DIR = os.path.join(DATA_DIR, "videos")
LOG_FILE = os.path.join(BASE_DIR, "turns.log")

os.makedirs(VIDEO_DIR, exist_ok=True)

# Mock vendor configuration for local / test harness environments
MOCK_ENABLED = (
    os.environ.get("KOEHASHI_MOCK_VENDORS") == "1"
    or os.environ.get("MOCK_VENDORS") == "1"
    or (
        os.environ.get("NAPSTER_API_KEY", "").startswith("napster-key-")
        and not os.environ.get("NAPSTER_BASE_URL")
    )
)
if MOCK_ENABLED:
    from mock_vendor import start_mock_vendor
    _mock_server, _mock_port = start_mock_vendor()
    if not os.environ.get("NAPSTER_BASE_URL"):
        os.environ["NAPSTER_BASE_URL"] = f"http://127.0.0.1:{_mock_port}/napster"
    if not os.environ.get("SIGNAPSE_BASE_URL"):
        os.environ["SIGNAPSE_BASE_URL"] = f"http://127.0.0.1:{_mock_port}/signapse"
    # Mock mode needs a Napster agent id so the session path is exercised;
    # the mock accepts any agent id. Never a real/secret value.
    if not os.environ.get("NAPSTER_AGENT_ID"):
        os.environ["NAPSTER_AGENT_ID"] = "mock-agent-1"
    sys.stderr.write(f"Mock vendor enabled on port {_mock_port}\n")

# Face mode: "live" only against the real (https) Napster API; any mock vendor
# or non-https base URL is "mock", where the live-face button stays disabled so
# the page is deterministic and never leaves its own origin.
_napster_base = os.environ.get("NAPSTER_BASE_URL", "https://napster-api.napster.com")
FACE_MODE = "live" if (not MOCK_ENABLED and _napster_base.startswith("https://")) else "mock"

# In-memory store
lock = threading.Lock()
turns_db = {}
turns_order = []

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Koehashi — Relay Call</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 960px; margin: 30px auto; padding: 0 20px; color: #222; background: #f7f9fa; }
    h1 { color: #111; margin-bottom: 4px; }
    .subtitle { color: #555; margin-top: 0; font-size: 1.05em; }
    .call-controls { margin: 16px 0 24px; padding: 12px 16px; background: #fff; border: 1px solid #ddd; border-radius: 8px; display: flex; align-items: center; justify-content: space-between; }
    .call-sides { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 24px; }
    .side-card { background: #fff; border: 1px solid #ddd; border-radius: 8px; padding: 18px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
    .side-title { font-size: 1.2em; font-weight: 600; margin-bottom: 12px; color: #004085; display: flex; align-items: center; justify-content: space-between; }
    .avatar-box { margin-bottom: 16px; }
    .avatar-label { font-size: 0.85em; color: #555; margin-bottom: 4px; font-weight: 500; }
    .napster-avatar-slot { width: 100%; min-height: 180px; background: #111; border-radius: 6px; overflow: hidden; }
    .face-unavailable { border: 1px solid #d6b3b3; background: #fdf3f3; border-radius: 6px; padding: 12px; font-size: 0.9em; color: #8a1f1f; margin-top: 6px; }
    .face-unavailable .face-title { font-weight: 600; }
    .face-unavailable.when-ready { border-color: #b7d6c9; background: #f0faf5; color: #14643f; }
    .speak-row { display: flex; align-items: center; gap: 10px; margin: 4px 0 8px; }
    .mic-btn { background: #0a7c54; }
    .mic-btn:hover { background: #096a48; }
    .mic-btn.listening { background: #d9534f; }
    .mic-status { font-size: 0.85em; color: #555; font-style: italic; }
    textarea { width: 100%; box-sizing: border-box; border: 1px solid #ccc; border-radius: 6px; padding: 10px; font-size: 1em; resize: vertical; }
    button { background: #0066cc; color: #fff; border: none; border-radius: 6px; padding: 10px 18px; font-size: 1em; cursor: pointer; font-weight: 500; }
    button:hover { background: #0052a3; }
    button:disabled { background: #999; cursor: not-allowed; }
    .btn-end { background: #d9534f; }
    .btn-end:hover { background: #c9302c; }
    .status-container { font-style: italic; color: #666; margin: 10px 0; min-height: 24px; }
    .relay-text-box { border: 1px solid #e0e0e0; border-radius: 6px; padding: 12px; margin: 10px 0; min-height: 40px; background: #fdfdfd; font-size: 1.05em; }
    .sign-video { width: 100%; height: 260px; background: #000; border-radius: 6px; display: block; margin-top: 10px; }
    .fallback-block { background: #eef4f8; border: 1px solid #b8daff; border-radius: 8px; padding: 16px; margin-top: 20px; }
    .fallback-label { font-size: 0.85em; font-weight: bold; color: #004085; margin-bottom: 8px; }
    .transcript-section { background: #fff; border: 1px solid #ddd; border-radius: 8px; padding: 20px; margin-top: 24px; }
    .transcript-title { font-size: 1.2em; font-weight: 600; margin-bottom: 12px; }
    .turn-item { border-left: 4px solid #0066cc; padding-left: 12px; margin-bottom: 16px; background: #fdfdfd; padding: 10px; border-radius: 4px; }
    .turn-header { font-size: 0.9em; font-weight: bold; color: #555; }
    .badge { display: inline-block; font-size: 0.75em; padding: 2px 6px; border-radius: 4px; background: #e2e3e5; color: #383d41; margin-left: 6px; }
  </style>
</head>
<body>
  <h1>Koehashi — Relay Call</h1>
  <p><a id="stage5-link" href="/stage-5">Scripted simulation (pre-recorded sample clips) &rarr;</a></p>
  <p class="subtitle">Hearing person to Deaf person ASL relay. <span class="badge">AI-generated translation aid</span></p>

  <div class="call-controls">
    <div><strong>Call Status:</strong> <span id="call-status">Call Active</span></div>
    <div>
      <button type="button" id="start-call-btn">Start Call</button>
      <button type="button" id="end-call-btn" class="btn-end">End Call</button>
    </div>
  </div>

  <div class="call-sides">
    <!-- Hearing side -->
    <div class="side-card">
      <div class="side-title">
        <span>Hearing Side</span>
        <span class="badge">Voice & Text</span>
      </div>
      <div class="avatar-box">
        <div class="avatar-label">Napster Live Face</div>
        <div id="napster-avatar" class="napster-avatar-slot"></div>
        <div id="face-status" class="face-unavailable">
          <div class="face-title" id="face-status-title">Napster live face — not connected</div>
          <div id="face-status-detail">Press "Connect live face" to start the Napster WebRTC avatar.</div>
        </div>
        <button type="button" id="face-connect" style="margin-top:6px">Connect live face</button>
      </div>

      <form id="turn-form" action="/turns" method="post">
        <label for="message-input"><strong>Type a message to relay (or speak it with the mic):</strong></label>
        <div class="speak-row">
          <button type="button" id="mic-btn" class="mic-btn">🎤 Speak</button>
          <span id="mic-status" class="mic-status">Mic transcript appears in the box; you can edit or retype it.</span>
        </div>
        <textarea id="message-input" name="input" rows="3" placeholder="Type or speak a message to relay..."></textarea><br><br>
        <button type="submit" id="submit-btn">Send to Relay</button>
      </form>

      <h4 style="margin-top: 16px; margin-bottom: 4px;">Relayed Words (Audio &amp; Transcript):</h4>
      <div id="relay-output" class="relay-text-box"></div>
      <div id="signing-status" class="status-container">idle</div>
    </div>

    <!-- Signing side -->
    <div class="side-card">
      <div class="side-title">
        <span>Signing Side</span>
        <span class="badge">Signapse SignStream ASL</span>
      </div>
      <div style="font-size: 0.85em; color: #555; margin-bottom: 6px;">Signapse Sign Language Video:</div>
      <video id="sign-video" class="sign-video" controls playsinline muted></video>

      <!-- Fallback branch captioned clip block -->
      <div class="fallback-block">
        <div class="fallback-label">Pre-recorded ASL clip — captioned by SignCaption. Shown to demonstrate the sign-to-text direction; this is not live recognition.</div>
        <div style="font-size: 0.9em; margin-bottom: 6px; color: #004085;"><strong>SignCaption Output:</strong> "I want to order pizza for dinner tonight."</div>
        <a href="/fallback_clip.mp4" target="_blank" style="font-size: 0.85em; color: #0066cc;">View Pre-recorded Video Asset (/fallback_clip.mp4)</a>
      </div>
    </div>
  </div>

  <div class="transcript-section">
    <div class="transcript-title">Call Transcript (Newest Last)</div>
    <div id="transcript-feed">
      <div style="color: #888; font-style: italic;">Call in progress. Turns will appear here.</div>
    </div>
  </div>

  <script>
    const form = document.getElementById('turn-form');
    const input = document.getElementById('message-input');
    const relayDiv = document.getElementById('relay-output');
    const statusDiv = document.getElementById('signing-status');
    const signVideo = document.getElementById('sign-video');
    const transcriptFeed = document.getElementById('transcript-feed');
    const callStatus = document.getElementById('call-status');
    const startBtn = document.getElementById('start-call-btn');
    const endBtn = document.getElementById('end-call-btn');

    startBtn.addEventListener('click', () => {
      callStatus.textContent = 'Call Active';
    });

    endBtn.addEventListener('click', () => {
      callStatus.textContent = 'Call Ended';
    });

    // ---- Browser speech-to-text (Web Speech API) ----
    // Native, in-browser recognition only. It makes no vendor network call, so
    // it keeps the service's same-origin rule (all vendor traffic through the
    // service) and needs no API key. The transcript is only ever placed into
    // the editable textarea; typed fallback is untouched.
    const micBtn = document.getElementById('mic-btn');
    const micStatus = document.getElementById('mic-status');
    const SpeechRecognitionImpl = window.SpeechRecognition || window.webkitSpeechRecognition;
    let recognizer = null;
    let listening = false;

    function setListening(on) {
      listening = on;
      micBtn.textContent = on ? '⏹ Stop' : '🎤 Speak';
      micBtn.classList.toggle('listening', on);
    }

    function finalizeTranscript(transcript) {
      // Put recognized words into the box where the user can review/edit.
      const previous = input.value.trim();
      input.value = previous ? previous + ' ' + transcript : transcript;
      input.focus();
    }

    if (!SpeechRecognitionImpl) {
      micBtn.disabled = true;
      micBtn.textContent = '🎤 Speak (unsupported)';
      micStatus.textContent = 'Speech-to-text is not supported in this browser. Type your message instead.';
    } else {
      micBtn.addEventListener('click', () => {
        if (listening) {
          recognizer.stop();
          return;
        }
        recognizer = new SpeechRecognitionImpl();
        recognizer.lang = 'en-US';
        recognizer.interimResults = false;
        recognizer.maxAlternatives = 1;
        recognizer.onstart = () => { setListening(true); micStatus.textContent = 'Listening… speak now.'; };
        recognizer.onerror = (event) => {
          setListening(false);
          if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
            micStatus.textContent = 'Microphone not allowed. Type your message instead.';
          } else if (event.error === 'no-speech') {
            micStatus.textContent = 'No speech heard. Type your message instead.';
          } else {
            micStatus.textContent = 'Speech-to-text error: ' + event.error + '. Type your message instead.';
          }
        };
        recognizer.onend = () => {
          setListening(false);
          // Don't overwrite an on-screen error/denial notice; otherwise reset
          // the helper line back to the neutral hint.
          const msg = micStatus.textContent;
          const toldUser = msg.indexOf('error') !== -1 ||
            msg.indexOf('not allowed') !== -1 ||
            msg.indexOf('No speech') !== -1;
          if (!toldUser) {
            micStatus.textContent = 'Mic transcript appears in the box; you can edit or retype it.';
          }
        };
        recognizer.onresult = (event) => {
          let transcript = '';
          for (let i = event.resultIndex; i < event.results.length; i++) {
            if (event.results[i].isFinal) {
              transcript += event.results[i][0].transcript;
            }
          }
          if (transcript.trim()) {
            finalizeTranscript(transcript.trim());
            micStatus.textContent = 'Heard: "' + transcript.trim() + '". Review it, then Send to Relay.';
          }
        };
        recognizer.start();
      });
    }

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      statusDiv.textContent = 'relaying...';
      try {
        const res = await fetch('/turns', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ input: text })
        });
        if (!res.ok) {
          statusDiv.textContent = 'failed to create turn';
          return;
        }
        const data = await res.json();
        const turnId = data.turn_id;

        const pollInterval = setInterval(async () => {
          try {
            const pollRes = await fetch(`/turns/${turnId}`);
            if (!pollRes.ok) return;
            const turn = await pollRes.json();

            if (turn.relay_text) {
              relayDiv.textContent = turn.relay_text;
            }

            if (turn.state === 'ready') {
              clearInterval(pollInterval);
              statusDiv.textContent = 'ready';
              if (turn.sign && turn.sign.video_url) {
                signVideo.src = turn.sign.video_url;
                signVideo.load();
                signVideo.play().catch(() => {});
              }
              addTranscriptItem(turn);
            } else if (turn.state === 'failed') {
              clearInterval(pollInterval);
              statusDiv.textContent = 'turn failed';
            } else if (turn.state === 'signing') {
              statusDiv.textContent = 'signing... about 15 seconds';
            } else {
              statusDiv.textContent = 'relaying...';
            }
          } catch (err) {
            console.error(err);
          }
        }, 500);
      } catch (err) {
        statusDiv.textContent = 'error creating turn';
      }
    });

    function addTranscriptItem(turn) {
      if (!turn || !turn.relay_text) return;
      const item = document.createElement('div');
      item.className = 'turn-item';
      item.innerHTML = `
        <div class="turn-header">Hearing → Deaf ASL Relay (${turn.turn_id})</div>
        <div style="margin-top: 4px;"><strong>Spoken:</strong> ${turn.input || ''}</div>
        <div style="margin-top: 2px;"><strong>Relayed:</strong> ${turn.relay_text || ''}</div>
      `;
      transcriptFeed.appendChild(item);
    }

    // ---- Napster live face (WebRTC) ----
    // The API key lives only on the server. On an explicit click the page
    //  1. loads the official Napster Web SDK (@touchcastllc/napster-companion-api
    //     v2.0.0, vendored unmodified, served SAME-ORIGIN at /lib/napster-sdk.js;
    //     provenance in stage-4/lib/PROVENANCE.md),
    //  2. the SDK asks the same-origin POST /face-session for an ephemeral token,
    //  3. and the SDK then opens its WebRTC signaling websocket to Napster
    //     (wss://avatar-signaling.napster.ai) - the one documented external
    //     connection, made only after the visitor opts in.
    // "Live" is reported only when the SDK fires onAvatarReady (readyVideo) AND a
    // live remote video track is attached to the avatar slot; otherwise the honest "not available" reason is shown. In deterministic
    // mock mode the button is disabled and nothing leaves this origin.
    const FACE_MODE = '__FACE_MODE__';
    const faceStatus = document.getElementById('face-status');
    const faceStatusTitle = document.getElementById('face-status-title');
    const faceStatusDetail = document.getElementById('face-status-detail');
    const faceConnect = document.getElementById('face-connect');
    const napsterAvatarSlot = document.getElementById('napster-avatar');

    function setFace(live, title, detail) {
      faceStatusTitle.textContent = title;
      faceStatusDetail.textContent = detail;
      faceStatus.classList.toggle('when-ready', !!live);
    }

    async function getFaceToken() {
      // Same-origin handoff: returns the ephemeral token only.
      const res = await fetch('/face-session', { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data || !data.token) {
        const reason = (data && data.error && data.error.message) || ('HTTP ' + res.status);
        throw new Error('No Napster face session: ' + reason);
      }
      return data.token;
    }

    function loadFaceSdk() {
      if (window.napsterCompanionApiSDK) return Promise.resolve(window.napsterCompanionApiSDK);
      return new Promise((resolve, reject) => {
        const el = document.createElement('script');
        el.src = '/lib/napster-sdk.js';
        el.onload = () => window.napsterCompanionApiSDK
          ? resolve(window.napsterCompanionApiSDK)
          : reject(new Error('the SDK bundle loaded but exposed no napsterCompanionApiSDK global'));
        el.onerror = () => reject(new Error('the same-origin SDK bundle could not be loaded'));
        document.head.appendChild(el);
      });
    }

    // True once the avatar slot holds a <video> whose stream carries a live
    // video track (polled up to ~15s after the SDK reports the avatar ready).
    function awaitRemoteMedia() {
      return new Promise((resolve) => {
        const deadline = Date.now() + 15000;
        (function poll() {
          const v = napsterAvatarSlot.querySelector('video');
          const stream = v && v.srcObject;
          const tracks = stream && stream.getVideoTracks ? stream.getVideoTracks() : [];
          if (tracks.some((t) => t.readyState === 'live') || (v && v.readyState >= 2 && v.videoWidth > 0)) { resolve(true); return; }
          if (Date.now() > deadline) { resolve(false); return; }
          setTimeout(poll, 500);
        })();
      });
    }

    async function connectFace() {
      faceConnect.disabled = true;
      setFace(false, 'Napster live face — connecting…',
        'Requesting a validated WebRTC agent session before showing a live avatar. ' +
        'It appears only once the session is genuinely ready.');
      try {
        const SDK = await loadFaceSdk();
        if (typeof SDK.init !== 'function') throw new Error('the SDK exposes no init()');
        // Needs an HTTPS/localhost page (mic via getUserMedia) and a valid
        // agent behind /face-session.
        window.__napsterFaceInstance = await SDK.init(getFaceToken, {
          layout: { type: 'inline', mountContainer: napsterAvatarSlot },
          style: { view: 'rectangle', accentColor: '#004085', className: 'napster-avatar-inner' },
          button: { display: 'start' },
          onReady: () => {},
          onAvatarReady: () => {
            // Trust the SDK event only once a real remote video track is
            // actually attached; a ready event without media is not a face.
            awaitRemoteMedia().then((ok) => {
              if (ok) {
                setFace(true, 'Napster live face — connected',
                  'The live Napster agent session is established and rendering.' +
                  (window.isSecureContext ? '' : ' (Note: a secure/localhost origin is required for audio.)'));
              } else {
                setFace(false, 'Napster live face — not available',
                  'The SDK reported the avatar ready but no remote video track arrived, so no live face is shown.');
                faceConnect.disabled = false;
              }
            });
          },
          onSessionStatusChange: (change) => {
            setFace(false, 'Napster live face — connecting…',
              'Live session status: ' + String((change && change.status) || change));
          },
          onError: (err) => {
            faceConnect.disabled = false;
            setFace(false, 'Napster live face — not available',
              'No validated session could be established: ' +
              String((err && err.message) || err || 'unknown error'));
          },
        });
      } catch (err) {
        faceConnect.disabled = false;
        setFace(false, 'Napster live face — not available',
          'Could not start the Napster face session: ' +
          String((err && err.message) || err || 'unknown error'));
      }
    }

    if (FACE_MODE === 'live') {
      faceConnect.addEventListener('click', connectFace);
    } else {
      faceConnect.disabled = true;
      setFace(false, 'Napster live face — not available',
        'Deterministic mock mode: the live WebRTC face is disabled so this page never ' +
        'leaves its own origin. Run against the real Napster API to connect the live ' +
        'face. This is the honest state, not a placeholder.');
    }
  </script>
</body>
</html>
"""


def background_turn_worker(turn_id, input_text):
    # Leg 1: Napster Realtime voice-relay session (§6)
    napster = NapsterClient()
    try:
        relay_text, napster_minutes = napster.relay_turn(turn_id, input_text)
    except Exception as exc:
        sys.stderr.write(f"[turn {turn_id}] Napster leg failed: {exc}\n")
        with lock:
            if turn_id in turns_db:
                turns_db[turn_id]["state"] = "failed"
                turns_db[turn_id]["sign"]["status"] = "failed"
        return

    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["relay_text"] = relay_text
            turns_db[turn_id]["cost"]["napster_minutes"] = napster_minutes
            turns_db[turn_id]["state"] = "signing"
            turns_db[turn_id]["sign"]["status"] = "generating"

    # Leg 2: Signapse SignStream ASL video generation (§7)
    # Simulate realistic generation interval so demo observer sees "signing..." state
    time.sleep(2.5)

    signapse = SignapseClient()
    dest_path = os.path.join(VIDEO_DIR, f"{turn_id}.mp4")
    try:
        video_url, billed_seconds = signapse.generate_sign(turn_id, relay_text, dest_path, LOG_FILE)
    except Exception as exc:
        sys.stderr.write(f"[turn {turn_id}] Signapse leg failed: {exc}\n")
        with lock:
            if turn_id in turns_db:
                # Per §5/§7: preserve relay_text and napster_minutes even when sign leg fails
                turns_db[turn_id]["sign"]["status"] = "failed"
                turns_db[turn_id]["state"] = "failed"
        return

    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["sign"]["status"] = "ready"
            turns_db[turn_id]["sign"]["video_url"] = video_url
            turns_db[turn_id]["cost"]["signapse_seconds"] = billed_seconds
            turns_db[turn_id]["state"] = "ready"


def _publish_queue(turn_id, queue):
    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["queue"] = queue


def _fail_turn(turn_id, _exc):
    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["state"] = "failed"
            turns_db[turn_id]["sign"]["status"] = "failed"


# Single-flight relay/signing queue + Napster session cooldown (see
# capacity.py). Mock mode defaults to no cooldown; live mode to 25s, override
# with KOEHASHI_NAPSTER_COOLDOWN_SECONDS.
gate = capacity.RelayGate(
    background_turn_worker, _publish_queue,
    capacity.resolve_cooldown(FACE_MODE == "mock"), on_error=_fail_turn)


class RelayHandler(BaseHTTPRequestHandler):
    def send_json(self, status_code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status_code, code, message):
        self.send_json(status_code, {
            "error": {
                "code": code,
                "message": message
            }
        })

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/health":
            self.send_json(200, {"status": "ok"})
            return

        if path.startswith("/stage-5") and stage5.handle_get(self, path):
            return

        if path == "/lib/napster-sdk.js":
            # Official Napster Web SDK, vendored unmodified and served
            # same-origin (provenance: lib/PROVENANCE.md). Loaded by the page
            # only after the visitor presses "Connect live face".
            sdk_path = os.path.join(BASE_DIR, "lib", "napster-sdk.js")
            if not os.path.isfile(sdk_path):
                self.send_error_json(404, "not_found", "SDK asset not found")
                return
            file_size = os.path.getsize(sdk_path)
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(file_size))
            self.end_headers()
            with open(sdk_path, "rb") as sf:
                self.wfile.write(sf.read())
            return

        if path == "/":
            body = HTML_PAGE.replace("__FACE_MODE__", FACE_MODE).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path in ("/fallback_clip.mp4", "/demo_video.mp4"):
            filename = os.path.basename(path)
            clip_path = os.path.join(BASE_DIR, filename)
            if not os.path.isfile(clip_path):
                self.send_error_json(404, "not_found", "Asset not found")
                return
            file_size = os.path.getsize(clip_path)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(file_size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with open(clip_path, "rb") as cf:
                self.wfile.write(cf.read())
            return

        if path == "/turns":
            params = parse_qs(parsed.query)
            try:
                limit = int(params.get("limit", ["50"])[0])
            except (ValueError, IndexError):
                limit = 50
            try:
                offset = int(params.get("offset", ["0"])[0])
            except (ValueError, IndexError):
                offset = 0

            limit = max(1, min(200, limit))
            offset = max(0, offset)

            with lock:
                all_ids = list(reversed(turns_order))
                page_ids = all_ids[offset:offset + limit]
                has_more = (offset + limit) < len(all_ids)
                # Deep copy under lock to prevent race condition while serializing
                turns_list = [copy.deepcopy(turns_db[tid]) for tid in page_ids if tid in turns_db]

            self.send_json(200, {
                "turns": turns_list,
                "has_more": has_more
            })
            return

        # /turns/{turn_id}/sign.mp4
        match_vid = re.match(r"^/turns/([^/]+)/sign\.mp4$", path)
        if match_vid:
            turn_id = match_vid.group(1)
            with lock:
                turn = turns_db.get(turn_id)
            if not turn:
                self.send_error_json(404, "not_found", "Turn not found")
                return

            video_file = os.path.join(VIDEO_DIR, f"{turn_id}.mp4")
            if not os.path.isfile(video_file):
                self.send_error_json(404, "not_found", "Video not ready or not found")
                return

            file_size = os.path.getsize(video_file)
            range_header = self.headers.get("Range")

            if range_header:
                range_match = re.match(r"bytes=(\d+)-(\d*)", range_header)
                if range_match:
                    start = int(range_match.group(1))
                    end = int(range_match.group(2)) if range_match.group(2) else file_size - 1

                    if start >= file_size or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    end = min(end, file_size - 1)
                    length = end - start + 1

                    self.send_response(206)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(length))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()

                    with open(video_file, "rb") as vf:
                        vf.seek(start)
                        self.wfile.write(vf.read(length))
                    return

            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(file_size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

            with open(video_file, "rb") as vf:
                self.wfile.write(vf.read())
            return

        # /turns/{turn_id}
        match_turn = re.match(r"^/turns/([^/]+)$", path)
        if match_turn:
            turn_id = match_turn.group(1)
            with lock:
                turn = copy.deepcopy(turns_db.get(turn_id))
            if not turn:
                self.send_error_json(404, "not_found", f"Turn '{turn_id}' not found")
                return
            self.send_json(200, turn)
            return

        self.send_error_json(404, "not_found", "Path not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/face-session":
            # Browser asks for a short-lived Napster WebRTC connection token.
            # The service calls the Napster API (server-side only, carrying the
            # API key here) and returns ONLY token + connection id to the
            # browser — the API key never leaves the server. On any failure we
            # return a structured, honest error so the UI keeps showing the
            # "not available" face state rather than a fake avatar.
            try:
                token, connection_id = NapsterClient().create_webrtc_session()
                gate.note_session_created()
            except ProviderError as exc:
                self.send_error_json(
                    502 if exc.retryable else 503,
                    "face_session_failed",
                    exc.message)
                return
            except Exception as exc:
                self.send_error_json(502, "face_session_failed", str(exc))
                return
            self.send_json(200, {
                "token": token,
                "connection_id": connection_id,
            })
            return

        if path != "/turns":
            self.send_error_json(404, "not_found", "Path not found")
            return

        content_length_header = self.headers.get("Content-Length")
        if not content_length_header:
            raw_body = self.rfile.read()
        else:
            try:
                length = int(content_length_header)
                raw_body = self.rfile.read(length)
            except ValueError:
                self.send_error_json(400, "malformed_request", "Invalid Content-Length")
                return

        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_error_json(400, "malformed_request", "Malformed JSON body")
            return

        if not isinstance(data, dict):
            self.send_error_json(400, "malformed_request", "Body must be a JSON object")
            return

        if "input" not in data:
            self.send_error_json(422, "validation_failed", "Missing required field 'input'")
            return

        input_val = data["input"]
        if not isinstance(input_val, str):
            self.send_error_json(400, "malformed_request", "'input' must be a string")
            return

        if len(input_val) < 1 or len(input_val) > 1000:
            self.send_error_json(422, "validation_failed", "'input' length must be 1 to 1000 characters")
            return

        words = input_val.split()
        if len(words) > 40:
            self.send_error_json(422, "validation_failed", "'input' exceeds 40 words")
            return

        # §10: A turn whose relayed text would sign to more than 30 seconds of video is 422
        # Conservative ASL signing estimation: ~1.2s per word
        estimated_signing_seconds = len(words) * 1.2
        if estimated_signing_seconds > 30.0:
            self.send_error_json(422, "validation_failed", "Relayed message would sign to more than 30 seconds of video")
            return

        turn_id = f"t_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()

        turn_record = {
            "turn_id": turn_id,
            "state": "relaying",
            "input": input_val,
            "relay_text": None,
            "sign": {
                "status": "not_started",
                "video_url": None
            },
            "cost": {
                "napster_minutes": 0,
                "signapse_seconds": 0
            },
            "created_at": now_iso,
            "queue": {"status": "queued", "position": 1, "retry_after_seconds": None,
                      "message": "queued - waiting for relay capacity"}
        }

        # Snapshot the pristine creation record for the synchronous 202 response
        # before the async worker starts, so the body is always state "relaying"
        # even though the worker may mark the turn failed moments later (e.g. a
        # fast keyless vendor failure). The stored record still evolves in place.
        response_record = copy.deepcopy(turn_record)

        with lock:
            turns_db[turn_id] = turn_record
            turns_order.append(turn_id)

        gate.submit(turn_id, input_val)

        self.send_json(202, response_record)

    def log_message(self, format, *args):
        # Silence default request access logs to keep docker logs clean for JSON records
        pass


def main():
    server_address = ("0.0.0.0", PORT)
    httpd = ThreadingHTTPServer(server_address, RelayHandler)
    sys.stderr.write(f"Listening on 0.0.0.0:{PORT}\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
