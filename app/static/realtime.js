import { track, trackLater } from '/events.js';
import { setBadge, setChip } from '/page.js';
import * as conversation from '/realtime-state.js';
import { createEvidence } from '/realtime-record.js';
import { CallError, RealtimeCall } from '/realtime-call.js';

const { PHASES } = conversation;
const ACK_MS = 8000;
const FINAL_TEXT_MS = 30000;
const AVATAR_START_MS = 20000;
const $ = (id) => document.getElementById(id);

let config = null;
let state = conversation.initialState();
let call = null;
let mock = null;
let releaseLock = null;
let sessionEndsAt = 0;
let stepTimer = null;
let stopSentAt = 0;
let lastApproved = '';
let voiceState = '';
const measured = new Map(); // item id -> ms from Stop to final text
const evidence = createEvidence();
let recorder = null; // evidence entries for the latest session
let savedVersion = 0;
let avatarStream = null;
let avatarTimer = null;
let sessionGranted = false; // the server opened the session of this call
let avatarAsked = false; // a reply was sent to the avatar, and its end is not known yet
let edited = false; // the text under review was changed

// The avatar can sign only in an admitted session that sends its video.
const avatarReady = () => !!call && !!avatarStream && conversation.inSession(state)
  && state.phase !== PHASES.WAITING;

// ---------------------------------------------------------------- view

const STATUS = {
  [PHASES.IDLE]: 'Not connected.',
  [PHASES.CONNECTING]: 'Connecting…',
  [PHASES.WAITING]: 'Waiting for a free recognition slot.',
  [PHASES.READY]: 'Ready. Press “Start signing”.',
  [PHASES.ARMING]: 'Starting… wait before you sign.',
  [PHASES.SIGNING]: 'Sign now. Press “Stop signing” when you finish.',
  [PHASES.FINISHING]: 'Working out the final text…',
  [PHASES.REVIEW]: 'Check the text. Nothing has been said yet.',
};

const CHIPS = {
  [PHASES.IDLE]: ['Idle', ''],
  [PHASES.CONNECTING]: ['Connecting', 'busy'],
  [PHASES.WAITING]: ['In line', 'wait'],
  [PHASES.READY]: ['Ready', 'good'],
  [PHASES.ARMING]: ['Starting', 'busy'],
  [PHASES.SIGNING]: ['Signing', 'rec'],
  [PHASES.FINISHING]: ['Working', 'busy'],
  [PHASES.REVIEW]: ['Your check', 'busy'],
};

function setText(id, value) {
  // Unchanged text is left alone so screen readers do not repeat it.
  if ($(id).textContent !== value) $(id).textContent = value;
}

function statusText() {
  if (state.phase === PHASES.WAITING && state.queuePosition !== null) {
    return `${STATUS.waiting} Your place in line: ${state.queuePosition}.`;
  }
  return STATUS[state.phase];
}

function avatarText() {
  const { status, text } = state.avatar;
  const quoted = text ? `: “${text}”` : '.';
  switch (status) {
    case 'sent': return 'Reply sent to the avatar. It has not started yet.';
    case 'late': return 'The avatar has not started. Please read the text.';
    case 'signing': return `The avatar is signing${quoted}`;
    case 'signed': return `The avatar finished signing${quoted}`;
    case 'stopping': return 'Stopping the avatar…';
    case 'stopped': return 'The avatar was stopped. The full reply is shown as text.';
    case 'failed': return 'The avatar could not sign this reply. Please read the text.';
    case 'ended': return 'The session ended before the avatar finished. The full reply is shown as text.';
    default:
  }
  if (!config || !config.avatar) return 'Replies are shown as text. The signing avatar is turned off.';
  if (avatarReady()) return 'The avatar is ready to sign the next reply.';
  if (call && conversation.inSession(state) && state.phase !== PHASES.WAITING) {
    return 'No avatar video arrived in this session. Replies are shown as text.';
  }
  return 'Replies are shown as text. The avatar can sign them only while a session is open.';
}

function renderAvatar() {
  $('avatar-box').hidden = !avatarStream;
  $('avatar-controls').hidden = !config || !config.avatar;
  setText('avatar-state', avatarText());
  $('btn-avatar-stop').disabled = !avatarReady() || !conversation.avatarMayContinue(state) || state.avatar.status === 'stopping';
  $('btn-avatar-again').disabled = !avatarReady() || conversation.avatarBusy(state) || !state.replies.length;
}

function renderHistory() {
  const items = [];
  state.records.forEach((r) => {
    if (r.status !== 'approved') return;
    const changed = r.approved !== r.raw.trim();
    items.push(`Deaf person: ${r.approved}${changed ? ' (corrected by the signer)' : ''}`);
  });
  state.replies.forEach((r) => items.push(`Hearing person: ${r.text}`));
  return items;
}

function render() {
  const { phase, review } = state;
  setText('status', statusText());
  setChip(...CHIPS[phase]);
  $('status').classList.toggle('recording', phase === PHASES.SIGNING);
  $('error').hidden = !state.error;
  setText('error', state.error ? `${state.error.message} (${state.error.code})` : '');

  $('consent').hidden = phase !== PHASES.IDLE;
  $('btn-connect').disabled = !config || phase !== PHASES.IDLE || !!call;
  $('btn-hangup').disabled = !call;
  $('btn-start').disabled = !conversation.canSign(state);
  $('btn-stop').disabled = phase !== PHASES.SIGNING;

  $('interim-box').hidden = phase !== PHASES.SIGNING && phase !== PHASES.FINISHING;
  setText('interim', state.interim);

  $('review').hidden = !review;
  if (review) {
    setText('review-raw', review.raw || '(no text was returned)');
    setText('review-meta', `Model: ${review.model || 'not stated'}.${review.confidence === null ? ''
      : ` Relative score: ${review.confidence.toFixed(2)}. It only helps compare results; it does not tell you whether the text is right.`}`);
    if ($('review-draft').value !== review.draft) $('review-draft').value = review.draft;
  }
  $('btn-approve').disabled = !conversation.canApprove(state);
  $('btn-again').disabled = !call;

  setText('approved-latest', lastApproved || 'Nothing yet.');
  $('btn-replay').disabled = !lastApproved;
  setText('voice-state', voiceState);
  setText('reply-latest', state.replies.length ? state.replies.at(-1).text : 'No reply yet.');
  renderAvatar();
  $('btn-save').disabled = evidence.version === 0;
  setText('usage', state.usageSeconds === null ? 'none yet' : String(state.usageSeconds));

  const history = renderHistory();
  if ($('history').children.length !== history.length) {
    $('history').replaceChildren(...history.map((line) => {
      const li = document.createElement('li');
      li.textContent = line;
      return li;
    }));
  }
  setText('session-record', JSON.stringify(state.records.map((r) => ({
    status: r.status,
    recognized: r.raw,
    approved: r.approved,
    model: r.model,
    relative_score: r.confidence,
    segments: r.segments,
    ms_from_stop_to_final_text: measured.get(r.itemId) ?? null,
    mock: config ? config.mode === 'mock' : null,
  })), null, 2));
}

// Keyboard users lose focus when the button they pressed becomes disabled, so
// move it to the next thing to do. Approve is never focused automatically.
const NEXT_FOCUS = {
  [PHASES.IDLE]: 'btn-connect',
  [PHASES.READY]: 'btn-start',
  [PHASES.SIGNING]: 'btn-stop',
  [PHASES.REVIEW]: 'review-draft',
};

// Of a long reply, `signed` means at least its first sentence.
const AVATAR_ENDS = new Set(['signed', 'stopped', 'failed', 'ended']);

function avatarEnded(outcome) {
  if (avatarAsked) track('realtime.avatar_done', { outcome });
  avatarAsked = false;
}

function update(next, reason) {
  const before = state.phase;
  if (next.avatar !== state.avatar) armAvatarTimer(next.avatar.status);
  if (next.records !== state.records || next.replies !== state.replies || next.review !== state.review) evidence.changed();
  if (recorder && next.error && next.error !== state.error) recorder.error(next.error, reason);
  if (next.review && !state.review) edited = false;
  if (next.avatar.status !== state.avatar.status && AVATAR_ENDS.has(next.avatar.status)) avatarEnded(next.avatar.status);
  state = next;
  if (state.phase !== before) armStepTimer();
  const active = document.activeElement;
  render();
  const lost = !active || active === document.body || active.disabled || !active.offsetParent;
  if (state.phase !== before && lost && NEXT_FOCUS[state.phase]) $(NEXT_FOCUS[state.phase]).focus();
}

// ------------------------------------------------------------- session

function armStepTimer() {
  clearTimeout(stepTimer);
  if (state.phase === PHASES.ARMING) {
    stepTimer = setTimeout(() => update(conversation.stepTimedOut(state, 'start_timeout',
      'Recognition did not start. Try again.')), ACK_MS);
  } else if (state.phase === PHASES.SIGNING) {
    stepTimer = setTimeout(stopSigning, config.max_utterance_seconds * 1000);
  } else if (state.phase === PHASES.FINISHING) {
    stepTimer = setTimeout(() => update(conversation.stepTimedOut(state, 'result_timeout',
      'No final text arrived. Please sign again.')), FINAL_TEXT_MS);
  }
}

function armAvatarTimer(status) {
  clearTimeout(avatarTimer);
  if (status === 'sent') avatarTimer = setTimeout(() => update(conversation.avatarLate(state)), AVATAR_START_MS);
}

// One session at a time in this browser, across tabs.
function takeLock() {
  if (!navigator.locks) return Promise.resolve(true);
  return new Promise((resolve) => {
    navigator.locks.request('koehashi-live-session', { ifAvailable: true }, (lock) => {
      if (!lock) { resolve(false); return undefined; }
      return new Promise((release) => { releaseLock = release; resolve(true); });
    });
  });
}

// Every event the page sends goes through here, so the record is complete.
function send(type, fields) {
  const id = call ? call.send(type, fields) : null;
  if (id) recorder.sent(type, id);
  return id;
}

function closeCall(reason) {
  const closing = call;
  // Best effort: the hang-up that follows ends the avatar even if this is lost.
  if (closing && conversation.avatarMayContinue(state)) send('slg.cancel');
  if (closing) recorder.close(reason);
  if (closing && sessionGranted) track('realtime.session_closed', { reason: reason || 'other' });
  sessionGranted = false;
  avatarStream = null;
  $('avatar-view').srcObject = null;
  call = null;
  sessionEndsAt = 0;
  $('self-view').srcObject = null;
  if (releaseLock) { releaseLock(); releaseLock = null; }
  return closing ? closing.hangUp() : Promise.resolve();
}

async function connect() {
  if (call || state.phase !== PHASES.IDLE) return;
  track('consent.given');
  const record = evidence.open();
  recorder = record;
  const opening = new RealtimeCall({
    callsUrl: config.calls_url,
    callFetch: mock && mock.fetch,
    onCamera: (stream) => { $('self-view').srcObject = stream; },
    onRetry: (attempt, attempts) => {
      if (call === opening) setText('status', `Sign-Speak is busy. Trying again (${attempt} of ${attempts})…`);
    },
    onAvatar: (stream) => {
      if (call !== opening || !config.avatar) return;
      avatarStream = stream;
      $('avatar-view').srcObject = stream;
      render();
    },
    onHttp: (step, status) => {
      if (call === opening && step === 'session_request') sessionGranted = status === 200;
      record.http(step, status);
    },
    onEvent: (event) => {
      if (call !== opening) return;
      record.received(event);
      if (event.type === 'slr.transcript.done' && stopSentAt) {
        measured.set(event.item_id, Math.round(performance.now() - stopSentAt));
        stopSentAt = 0;
      }
      const next = conversation.onServerEvent(state, event);
      const ended = event.type === 'session.ended' || (event.type === 'error' && event.fatal === true);
      if (ended) closeCall(event.reason || (event.error && event.error.code));
      update(next, event.reason);
    },
    onClosed: (err) => {
      if (call !== opening) return;
      closeCall(err.code);
      update(conversation.sessionClosed(state, { code: err.code, message: err.message, fatal: true }));
    },
  });
  call = opening; // set before any await, so a double click cannot open two
  update(conversation.connect(state));
  try {
    if (!await takeLock()) {
      throw new CallError('already_open', 'A live session is already open in another tab. End it first.');
    }
    if (call !== opening) return;
    await opening.start();
    if (call === opening) sessionEndsAt = Date.now() + config.max_session_seconds * 1000;
  } catch (err) {
    if (call !== opening) return;
    if (/^camera_/.test(err.code)) track('device.failed');
    closeCall(err.code || 'call_failed');
    update(conversation.sessionClosed(state, {
      code: err.code || 'call_failed', message: err.message, fatal: true,
    }));
  }
}

function hangUp(error) {
  closeCall(error ? error.code : 'ended_by_user');
  update(conversation.sessionClosed({ ...state, error: null }, error));
}

function startSigning() {
  if (!conversation.canSign(state) || !call) return;
  if (send('slr.start')) {
    track('record.start');
    update(conversation.startSigning(state));
  }
}

function stopSigning() {
  if (state.phase !== PHASES.SIGNING || !call) return;
  if (send('slr.stop')) {
    track('record.stop');
    stopSentAt = performance.now();
    update(conversation.stopSigning(state));
  }
}

function tick() {
  const left = sessionEndsAt ? Math.max(0, Math.ceil((sessionEndsAt - Date.now()) / 1000)) : null;
  setText('time-left', left === null ? '' : `Session ends in ${left} s`);
  if (left === 0) {
    hangUp({ code: 'time_limit', message: 'The session reached its time limit and was closed.', fatal: true });
  }
}

// --------------------------------------------------------------- voice

function say(message) {
  const synth = window.speechSynthesis;
  if (!synth || !window.SpeechSynthesisUtterance) {
    voiceState = 'This browser has no voice. Please read the text.';
    return;
  }
  synth.cancel();
  const utterance = new SpeechSynthesisUtterance(message);
  utterance.lang = 'en-US';
  // Prefer a voice that runs on this device.
  const voices = synth.getVoices().filter((v) => v.lang.startsWith('en'));
  const voice = voices.find((v) => v.localService) || voices[0];
  if (voice) utterance.voice = voice;
  const show = (value) => () => { voiceState = value; render(); };
  utterance.onstart = show('Speaking…');
  utterance.onend = show('Said aloud.');
  utterance.onerror = show('The voice did not play. Please read the text.');
  voiceState = 'Starting the voice…';
  synth.speak(utterance);
}

function approve() {
  if (!conversation.canApprove(state)) return;
  track('approve.click', { edited: state.review.draft.trim() !== state.review.raw.trim() });
  const next = conversation.approve(state, !!call);
  lastApproved = next.records.at(-1).approved;
  say(lastApproved);
  update(next);
}

// -------------------------------------------------------------- avatar

// The newest reply replaces the one being signed; the older text stays in the
// conversation list.
function askForSigning(message) {
  if (!avatarReady()) return null;
  if (conversation.avatarMayContinue(state)) send('slg.cancel');
  const id = send('slg.render', { text: message });
  if (id) {
    avatarEnded('replaced');
    track('realtime.avatar_requested');
    avatarAsked = true;
  }
  return id;
}

function sendReply() {
  const message = $('reply-text').value.trim();
  const tooLong = message.length > conversation.MAX_REPLY;
  $('reply-problem').hidden = !tooLong;
  setText('reply-problem', tooLong
    ? `This reply has ${message.length} characters. The limit is ${conversation.MAX_REPLY}. Nothing was sent.` : '');
  if (!message || tooLong) return;
  $('reply-text').value = '';
  track('reply.click', { chars: message.length });
  update(conversation.reply(state, message, askForSigning(message)));
}

function signAgain() {
  if (!state.replies.length) return;
  const { text } = state.replies.at(-1);
  const id = askForSigning(text);
  if (id) update(conversation.askAvatar(state, id, text));
}

function stopAvatar() {
  if (avatarReady() && conversation.avatarMayContinue(state) && send('slg.cancel')) update(conversation.stopAvatar(state));
}

// -------------------------------------------------------------- record

function saveRecord() {
  const version = evidence.version;
  const data = JSON.stringify(evidence.build({ config, state, measured }), null, 2);
  const stamp = new Date().toISOString().replace(/[-:]/g, '').replace(/\..*/, 'Z');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([data], { type: 'application/json' }));
  link.download = `koehashi-${config.mode}-session-${stamp}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  savedVersion = version;
  trackLater('record.save');
  setText('save-state', `Record sent to your downloads as ${link.download}.`);
}

// --------------------------------------------------------------- start

$('btn-connect').addEventListener('click', connect);
$('btn-hangup').addEventListener('click', () => {
  track('session.end');
  hangUp(null);
});
$('btn-start').addEventListener('click', startSigning);
$('btn-stop').addEventListener('click', stopSigning);
$('btn-approve').addEventListener('click', approve);
function discard() {
  track('discard.click');
  update(conversation.discard(state, !!call));
}
$('btn-discard').addEventListener('click', discard);
$('btn-again').addEventListener('click', () => {
  discard();
  startSigning();
});
$('btn-replay').addEventListener('click', () => { say(lastApproved); render(); });
$('review-draft').addEventListener('input', (e) => {
  if (!edited) track('review.edit');
  edited = true;
  update(conversation.edit(state, e.target.value));
});
$('reply-form').addEventListener('submit', (e) => {
  e.preventDefault();
  sendReply();
});
$('btn-avatar-again').addEventListener('click', signAgain);
$('btn-avatar-stop').addEventListener('click', stopAvatar);
$('btn-save').addEventListener('click', saveRecord);
// A live record cannot be repeated for free, so ask before it is lost.
window.addEventListener('beforeunload', (e) => {
  if (config && config.mode === 'live' && evidence.version !== savedVersion) e.preventDefault();
});
window.addEventListener('pagehide', () => { if (call) hangUp(null); });
setInterval(tick, 500);

function showMode() {
  const banner = $('mode-banner');
  setBadge(config.mode);
  if (config.mode === 'mock') {
    banner.className = 'banner mock';
    banner.textContent = 'MOCK MODE — not live recognition. The text is a fixed sample and your signing is not read.';
    $('consent-text').textContent = 'Mock mode: your camera is shown on this page only. No video leaves this computer.';
    setText('avatar-label', 'MOCK avatar: a moving test picture, not signing.');
  } else {
    banner.className = 'banner live';
    banner.textContent = `LIVE — text comes from Sign-Speak IRIS 5 (${config.model}). It can be wrong, so the signer checks it first.`;
    $('consent-text').textContent = 'While the session is open, your camera video goes to Sign-Speak, a '
      + 'company outside this app, to be turned into English. Its terms let it keep content and use it to train '
      + 'its AI models. Only continue if you agree and everyone in view agrees.';
    setText('avatar-label', 'Sign-Speak’s AI avatar, not a human interpreter. It can make mistakes; the typed reply is above.');
    if (config.avatar) setText('reply-note', 'While a session is open, your reply is also sent to Sign-Speak to be signed.');
  }
}

async function init() {
  try {
    const answer = await fetch('/realtime/config');
    if (!answer.ok) throw new Error();
    config = await answer.json();
    if (config.mode === 'mock') {
      mock = (await import('/realtime-mock.js')).createMockSignSpeak({ avatar: config.avatar });
      window.koehashiMock = mock; // lets offline tests send their own events
    }
    showMode();
  } catch (err) {
    config = null;
    $('mode-banner').className = 'banner off';
    $('mode-banner').textContent = 'This page could not load its settings. Reload to try again.';
  }
  render();
}

init();
