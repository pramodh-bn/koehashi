// The Assist page: shows the conversation with the simulated desk, and connects
// its buttons to flow.js (the rules), signing.js (live) and replay.js (written).

import { track } from '/events.js';
import { $, setBadge, setChip, setText } from '/page.js';
import { CLIPS, PREVIEW, PREVIEW_LABEL, loadClip, whyNoClip } from './clips.js';
import { ORDER, SENTENCES, SLOTS, when } from './desk.js';
import * as flow from './flow.js';
import { STEPS } from './replay.js';
import { Signing } from './signing.js';

const REPLAY = 'REPLAY — prerecorded demo, not live recognition';
const REPLAY_STEP_MS = 5000;
const SAMPLES = {
  request: '[MOCK] I want to change my delivery to Saturday.', choose: '[MOCK] Saturday afternoon, please.', review: '[MOCK] Yes, that is right.',
};

let config = null;
let signing = null;
let state = flow.initialState();
let replay = null; // { step, state, timer } while the written demo is shown. It never touches `state` or `signing`.
let problem = '';
let editTold = false;
let previewWorks = false; // the server allows the private preview, and its clip has loaded

const shown = () => (replay ? replay.state : state);

// ---------------------------------------------------------------- view

function statusNow() {
  if (replay) return ['Replay', 'wait', 'You are watching the replay.'];
  const { desk, card } = state;
  if (desk.stage === 'done') return ['Done', 'good', 'Finished. Your simulated receipt is ready.'];
  if (card && !card.approved) return ['Your check', 'busy', 'Check the text. The desk has not seen it.'];
  switch (signing && signing.phase) {
    case 'connecting': return ['Connecting', 'busy', 'Connecting…'];
    case 'waiting': return ['In line', 'wait', 'Waiting for a free recognition slot.'];
    case 'arming': return ['Starting', 'busy', 'Starting… wait before you sign.'];
    case 'signing': return ['Signing', 'rec', 'Sign now. Press “Stop signing” when you finish.'];
    case 'finishing': return ['Working', 'busy', 'Working out the text…'];
    default:
  }
  if (desk.stage === 'review') return ['Your check', 'busy', 'Check the time, then confirm it.'];
  const sign = card ? 'Sign your next answer' : 'Start signing';
  const how = signing && signing.isReady ? `Press “${sign}”, or type.` : 'Start the camera to sign, or type.';
  return desk.stage === 'choose' ? ['Your turn', 'good', `Choose a time. ${how}`] : ['Your turn', 'good', `Say what you need. ${how}`];
}

const CLIP_NOTES = {
  pending_review: 'ASL clip pending fluent review. Please read the text.',
  missing: 'The ASL clip is not here. Please read the text.',
  mismatch: 'The ASL clip does not match this text and is not shown. Please read the text.',
  load_error: 'The ASL clip could not be played. Please read the text.',
};

// One sentence of the desk. The text is always there; its clip only if everything matches.
function line(key) {
  const text = SENTENCES[key];
  const item = document.createElement('li');
  const note = Object.assign(document.createElement('p'), { className: 'meta' });
  item.dataset.key = key;
  item.append(Object.assign(document.createElement('p'), { className: 'line', textContent: text }), note);
  const fallBack = (why) => {
    item.querySelectorAll('video').forEach((video) => video.remove());
    note.textContent = CLIP_NOTES[why];
    if (!replay) track('assist.clip_fallback', { reply: key, why });
  };
  const why = whyNoClip(key, text, CLIPS);
  if (why) {
    fallBack(why);
    return item;
  }
  note.textContent = 'Loading the ASL clip…';
  loadClip(CLIPS[key]).then((blob) => {
    const video = Object.assign(document.createElement('video'), { controls: true, muted: true, playsInline: true });
    const url = URL.createObjectURL(blob);
    const done = () => URL.revokeObjectURL(url);
    video.setAttribute('aria-label', `ASL: ${text}`);
    video.addEventListener('error', () => { done(); fallBack('load_error'); });
    video.addEventListener('playing', () => { if (!replay) track('assist.clip_play', { reply: key }); }, { once: true });
    video.src = url;
    note.textContent = 'PRERECORDED ASL — reviewed by a fluent signer';
    item.insertBefore(video, note);
    const first = item === $('says').firstElementChild; // two clips at once cannot be followed
    if (first && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) video.play().catch(() => {});
  }).catch((err) => fallBack(err.message in CLIP_NOTES ? err.message : 'load_error'));
  return item;
}

// Only on a server started with --clip-preview. The desk's own sentences, with the exact times, stay where they are.
function setUpPreview() {
  if (config.clip_preview !== true) return;
  const video = $('preview-clip');
  setText('preview-label', PREVIEW_LABEL);
  setText('preview-text', PREVIEW.text);
  video.setAttribute('aria-label', `${PREVIEW_LABEL}. ASL: ${PREVIEW.text}`);
  video.addEventListener('loadeddata', () => { previewWorks = true; render(); });
  video.addEventListener('error', () => { previewWorks = false; render(); }); // no clip, no panel
  // Loaded first, because the server sends a file in one piece, and then nobody could go back to see the signing again.
  fetch(PREVIEW.file).then((answer) => (answer.ok ? answer.blob() : null)).then((blob) => { if (blob) video.src = URL.createObjectURL(blob); }).catch(() => {});
}

function renderPreview({ desk }) {
  const show = previewWorks && desk.stage === 'choose' && desk.says.join() === 'offer_1,offer_2';
  if (show === !$('preview').hidden) return;
  const video = $('preview-clip');
  $('preview').hidden = !show;
  video.pause();
  video.currentTime = 0;
  if (show && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) video.play().catch(() => {});
}

function renderDesk({ desk, booking, receipt }) {
  setText('booking', `${ORDER} — ${when(booking)}`);
  const keys = desk.says.join();
  if ($('says').dataset.keys !== keys) {
    $('says').dataset.keys = keys;
    $('says').replaceChildren(...desk.says.map(line));
  }
  const s = shown();
  $('slots').hidden = !['choose', 'review'].includes(desk.stage);
  SLOTS.forEach((slot) => {
    const button = $(`btn-slot-${slot.id}`);
    button.disabled = !!replay || !flow.canSelect(s);
    button.setAttribute('aria-pressed', String(desk.selected === slot.id));
  });
  $('slots-note').hidden = !!replay || flow.canSelect(s);
  const selected = SLOTS.find((slot) => slot.id === desk.selected);
  $('slot-review').hidden = desk.stage !== 'review';
  setText('selected', selected ? when(selected) : '');
  $('btn-confirm').disabled = !!replay || !flow.canConfirm(s);
  $('receipt').hidden = !receipt;
  if (receipt) {
    setText('receipt-order', receipt.order);
    setText('receipt-new', when(receipt.to));
    setText('receipt-old', when(receipt.from));
  }
  if ($('received').children.length !== desk.received.length || $('received').textContent !== desk.received.join('')) {
    $('received').replaceChildren(...desk.received.map((text) => Object.assign(document.createElement('li'), { textContent: text })));
  }
}

function renderCard({ card, desk }) {
  $('review').hidden = !card;
  $('btn-approve').disabled = !!replay || !flow.canApprove(shown());
  ['btn-edit', 'btn-resign', 'btn-retype', 'btn-cancel'].forEach((id) => { $(id).disabled = !!replay || !card || desk.stage === 'done'; });
  if (!card) return;
  setText('review-title', card.raw === null ? 'Type your answer' : 'Is this what you signed?');
  const from = replay ? 'Written text for the replay' : config && config.mode === 'mock' ? 'MOCK sample, not recognition' : 'IRIS 5 returned';
  setText('review-source', card.raw === null ? 'You are typing this answer.' : `${from}: “${card.raw}”`);
  if ($('review-draft').value !== card.text) $('review-draft').value = card.text;
  $('review-draft').readOnly = !!replay;
  setText('review-state', card.approved ? '✓ Approved. The desk has this text. If you change it, the desk’s answer is taken back.' : 'Not approved. The desk has not seen this text.');
}

function renderCamera({ desk }) {
  const phase = signing ? signing.phase : 'idle';
  const over = desk.stage === 'done';
  $('camera').hidden = !!replay || over;
  $('over').hidden = !!replay || !over;
  $('consent').hidden = phase !== 'idle';
  $('stage').hidden = !signing || !signing.isOpen;
  $('btn-connect').disabled = !signing || signing.isOpen;
  $('btn-hangup').disabled = !signing || !signing.isOpen;
  // With an approved card, these would replace that answer. "Sign again" and "Clear and type" say so.
  $('btn-start').disabled = !signing || !signing.isReady || !!state.card;
  $('btn-stop').disabled = phase !== 'signing';
  $('btn-type').disabled = !config || !!state.card || (signing && signing.isBusy);
  $('answer').hidden = !!replay || !state.card || !state.card.approved;
  $('btn-next-sign').disabled = !signing || !signing.isReady;
  $('interim-box').hidden = phase !== 'signing' && phase !== 'finishing';
  setText('interim', signing ? signing.interim : '');
}

function showTimeLeft() {
  const left = signing && !replay ? signing.secondsLeft : null;
  setText('time-left', left === null ? '' : `Session ends in ${left} s`);
}

function render() {
  const s = shown();
  const [chip, look, text] = statusNow();
  setChip(chip, look);
  setText('status', text);
  $('status').classList.toggle('recording', chip === 'Signing');
  setText('error', replay ? '' : problem);
  $('error').hidden = !!replay || !problem;
  renderCamera(s);
  renderCard(s);
  renderDesk(s);
  renderPreview(s);
  $('replay').hidden = !replay;
  $('btn-replay').disabled = !config || !!replay || (signing && signing.isOpen);
  $('btn-reset').disabled = !config || !!replay;
  $('btn-again').disabled = !!replay;
  showTimeLeft();
  if (replay) {
    setText('replay-caption', replay.step ? STEPS[replay.step - 1].caption : 'A customer wants to move a delivery to Saturday.');
    setText('replay-count', `Step ${replay.step} of ${STEPS.length}`);
    $('btn-next').disabled = replay.step === STEPS.length;
    $('btn-auto').disabled = replay.step === STEPS.length;
    $('btn-auto').setAttribute('aria-pressed', String(!!replay.timer));
  }
}

const usable = (e) => e && !e.disabled && e.offsetParent;

// Shows the next state. If the button that was pressed is gone, the keyboard
// goes on at `next`. Approve and Confirm are never chosen for anyone.
function update(next, focus = []) {
  state = next;
  if (!state.card || state.card.approved) editTold = false;
  render();
  const active = document.activeElement;
  if (active && active !== document.body && usable(active) && !focus.force) return;
  const target = [...focus, 'btn-stop', 'btn-start', 'btn-next-sign', 'btn-connect', 'btn-type', 'btn-reset'].map($).find(usable);
  if (target) target.focus();
}
const to = (...ids) => Object.assign(ids, { force: true });

// ------------------------------------------------------------- answers

const AFTER = { choose: 'says-title', review: 'slot-review-title', request: 'says-title', done: 'receipt-title' };

function report(before) {
  const { desk } = state;
  if (desk === before.desk) return;
  if (desk.says !== before.desk.says && desk.says[0] !== 'offer_1' && desk.stage !== 'done') track('assist.clarify', { reply: desk.says[0] });
  if (desk.stage === 'choose' && before.desk.stage === 'request') track('assist.offer');
  if (desk.selected && desk.selected !== before.desk.selected) track('assist.slot_selected', { slot: desk.selected });
}

function approve() {
  if (!flow.canApprove(state)) return;
  const before = state;
  const { raw, text } = state.card;
  track('assist.approve', { edited: raw !== null && raw.trim() !== text.trim(), source: raw === null ? 'typed' : 'signed' });
  const next = flow.approve(state);
  update(next, to(AFTER[next.desk.stage]));
  report(before);
}

function select(id) {
  const before = state;
  update(flow.select(state, id), to('slot-review-title'));
  report(before);
}

function confirm() {
  if (!flow.canConfirm(state)) return; // a second click changes nothing
  const slot = state.desk.selected;
  track('assist.confirm', { slot });
  signing.close();
  update(flow.confirm(state), to('receipt-title'));
  track('assist.receipt', { slot });
}

function startSigning(from = state) {
  problem = '';
  if (signing.start()) update(flow.begin(from));
}

function typeAnswer(from = state) {
  track('assist.type');
  update(flow.type(from), to('review-draft'));
}

function signAgain() {
  track('assist.resign');
  update(flow.resign(state));
  if (signing.isReady) startSigning();
  else if (!signing.isOpen) { problem = 'Start the camera to sign again, or type.'; render(); }
}

function recognized(text) {
  track('assist.recognized');
  const before = state;
  update(flow.recognized(state, text), to(text.trim() ? 'review-draft' : 'says-title'));
  report(before);
}

function failed(code, message) {
  track('assist.error', { reason: code });
  problem = `${message} You can type instead. (${code})`;
  update(flow.stopped(state));
}

function reset() {
  track('assist.reset');
  signing.close();
  problem = '';
  update(flow.initialState(), to('btn-connect'));
}

// -------------------------------------------------------------- replay

function step() {
  if (!replay || replay.step === STEPS.length) return;
  replay.state = STEPS[replay.step].run(replay.state);
  replay.step += 1;
  if (replay.step === STEPS.length) pause();
  render();
  if (document.activeElement.disabled || document.activeElement === document.body) $('btn-close-replay').focus();
}

function pause() {
  clearInterval(replay.timer);
  replay.timer = null;
}

function openReplay() {
  if (replay || signing.isOpen) return;
  track('assist.replay_started');
  replay = { step: 0, state: flow.initialState(), timer: null };
  showMode();
  render();
  $('replay-title').focus();
}

function closeReplay() {
  pause();
  replay = null;
  showMode();
  render();
  $('btn-replay').focus();
}

// --------------------------------------------------------------- start

function showMode() {
  const banner = $('mode-banner');
  if (replay) {
    setBadge('replay');
    banner.className = 'banner replay';
    banner.textContent = REPLAY;
    return;
  }
  setBadge(config.mode);
  if (config.mode === 'mock') {
    banner.className = 'banner mock';
    banner.textContent = 'MOCK MODE — not live recognition. When you sign, a fixed sample appears and your signing is not read. You can also type.';
    $('consent-text').textContent = 'Mock mode: your camera is shown on this page only. No video leaves this computer.';
  } else {
    banner.className = 'banner live';
    banner.textContent = `LIVE — the text of your signing comes from Sign-Speak IRIS 5 (${config.model}). It can be wrong, so you check it first.`;
    $('consent-text').textContent = 'While the session is open, your camera video goes to Sign-Speak, a company outside this app, to be turned into '
      + 'English. Its terms let it keep content and use it to train its AI models. Only continue if you agree and everyone in view agrees.';
  }
}

function listen() {
  const on = (id, action) => $(id).addEventListener('click', action);
  on('btn-connect', () => { problem = ''; signing.connect(); });
  on('btn-hangup', () => { track('session.end'); signing.close(); update(flow.stopped(state)); });
  on('btn-start', () => startSigning());
  on('btn-next-sign', () => startSigning(flow.next(state)));
  on('btn-next-type', () => typeAnswer(flow.next(state)));
  on('btn-stop', () => signing.stop());
  on('btn-type', () => typeAnswer());
  on('btn-approve', approve);
  on('btn-edit', () => { const e = $('review-draft'); e.focus(); e.setSelectionRange(e.value.length, e.value.length); });
  on('btn-resign', signAgain);
  on('btn-retype', () => typeAnswer());
  on('btn-cancel', () => { track('assist.cancel'); update(flow.cancel(state)); });
  on('btn-slot-1', () => select(1));
  on('btn-slot-2', () => select(2));
  on('btn-confirm', confirm);
  on('btn-reset', reset);
  on('btn-again', reset);
  on('btn-replay', openReplay);
  on('btn-next', step);
  on('btn-auto', () => { if (replay.timer) pause(); else { step(); if (replay.step < STEPS.length) replay.timer = setInterval(step, REPLAY_STEP_MS); } render(); });
  on('btn-close-replay', closeReplay);
  $('review-draft').addEventListener('input', (e) => {
    if (!editTold && state.card && state.card.raw !== null) track('assist.edit');
    update(flow.edit(state, e.target.value));
    editTold = true;
  });
  window.addEventListener('pagehide', () => signing.close());
  setInterval(() => { signing.closeIfOver(); showTimeLeft(); }, 500);
}

async function init() {
  SLOTS.forEach((slot) => setText(`btn-slot-${slot.id}`, `Option ${slot.id}: ${when(slot)}`));
  try {
    const answer = await fetch('/realtime/config');
    if (!answer.ok) throw new Error();
    config = await answer.json();
    let mock = null;
    if (config.mode === 'mock') {
      mock = (await import('/realtime-mock.js')).createMockSignSpeak({ avatar: false, line: () => SAMPLES[state.desk.stage] });
      window.koehashiMock = mock; // lets offline tests send their own events
    }
    signing = new Signing({
      config,
      callFetch: mock && mock.fetch,
      onChange: () => update(state),
      onCamera: (stream) => { $('self-view').srcObject = stream; },
      onText: recognized,
      onProblem: failed,
      track,
    });
    showMode();
    listen();
    setUpPreview();
    track('assist.view');
  } catch {
    config = null;
    $('mode-banner').className = 'banner off';
    $('mode-banner').textContent = 'This page could not load its settings. Reload to try again.';
  }
  render();
}

init();
