// What both pages share: the server's state, recording a turn, and showing it.
// The server decides whose turn it is. A page only asks.

import { createCapture } from '/capture.js';
import { track } from '/events.js';

export const $ = (id) => document.getElementById(id);
export const setText = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };

const POLL_MS = 400;
const WHO = { speaker: 'The hearing person', deaf: 'The Deaf person' };
const STEPS = {
  transcription: 'Turning the speech into text…',
  avatar: 'Making the signing video…',
  recognition: 'IRIS 5 is reading the signing…',
  speech: 'Making the voice…',
};
const RESULTS = { not_run: 'not run', running: 'running', completed: 'done', failed: 'failed', stopped: 'canceled' };

// A word and a color for the state, next to the full sentence.
export function setChip(text, look) {
  setText('status-chip', text);
  $('status-chip').className = `chip ${look}`;
}

export function setBadge(mode) {
  setText('mode-badge', mode.toUpperCase());
  $('mode-badge').className = `badge ${mode}`;
}

export function createPage({ side, kind, device, live, mock, onState }) {
  const page = { config: null, state: null };
  const capture = createCapture(kind, () => {
    if (mine) cancel();
    say(`The ${device} stopped working. Turn it on again to continue.`);
  });
  let mine = null; // the turn this page is recording
  let busy = false; // a click is being handled
  let starting = false; // the recorder has not begun yet
  let claimed = null; // the turn it will record
  let stopAt = 0;
  let localError = '';
  let reachable = true;
  let parked = false; // focus waits on the status line

  const say = (message) => { localError = message; render(); };

  async function send(path, body, type = 'application/json') {
    let answer;
    try {
      answer = await fetch(path, { method: 'POST', headers: { 'Content-Type': type }, body: type === 'application/json' ? JSON.stringify(body || {}) : body });
    } catch {
      throw new Error('The app did not answer. Is it still running?');
    }
    const data = await answer.json();
    if (!answer.ok) throw new Error(data.error.message);
    return data;
  }

  // One action at a time, so a double click cannot start two.
  async function act(action) {
    if (busy) return;
    busy = true;
    localError = '';
    render();
    try {
      await action();
    } catch (err) {
      localError = err.message;
    }
    busy = false;
    if (polling) await polling; // it may have been answered before the action
    await poll();
  }
  page.act = act;
  page.send = send;

  const connect = () => act(async () => {
    track('consent.given');
    try {
      await capture.open();
    } catch {
      track('device.failed');
      throw new Error(`The ${device} could not be turned on. Check that it is connected and allowed for this page.`);
    }
  });

  const start = () => act(async () => {
    starting = true;
    render();
    try {
      claimed = (await send('/turns', { side })).turn;
      try {
        await capture.start();
      } catch {
        await send(`/turns/${claimed}/cancel`);
        throw new Error('This browser could not start recording.');
      }
      mine = claimed;
      track('record.start');
    } finally {
      starting = false;
      claimed = null;
    }
    stopAt = Date.now() + page.config.max_recording_seconds * 1000;
  });

  const stop = () => act(async () => {
    const turn = mine;
    if (turn === null) return;
    mine = null;
    track('record.stop');
    try {
      const recording = await capture.stop();
      await send(`/turns/${turn}/recording`, recording, recording.type);
    } catch (err) {
      await send(`/turns/${turn}/cancel`).catch(() => {});
      throw err.message === 'recorder' || err.name === 'EncodingError'
        ? new Error('The recording could not be read. Please try again.') : err;
    }
  });

  function cancel() {
    const turn = mine === null ? page.state.turn : mine;
    mine = null;
    capture.drop();
    return act(() => send(`/turns/${turn}/cancel`));
  }

  function off() {
    if (mine !== null) cancel();
    capture.close();
    render();
  }

  function statusText() {
    if (!reachable) return 'The app is not answering.';
    if (starting) return 'Getting ready…';
    const { phase, acting, step } = page.state;
    const me = acting === side;
    if (phase === 'recording') {
      if (mine === null) return me ? 'Getting ready…' : `${WHO[acting]} is ${acting === 'deaf' ? 'signing' : 'speaking'}.`;
      return `Recording. Press Stop when you finish. ${Math.max(0, Math.ceil((stopAt - Date.now()) / 1000))} seconds left.`;
    }
    if (phase === 'review') return me ? 'Check the text, then approve or discard it.' : 'The signer is checking the text.';
    if (phase === 'working' || phase === 'speaking') return STEPS[step] || 'Working…';
    if (page.state.live_turns_left === 0) return 'This server has used all its live turns.';
    return capture.on ? 'Nobody is acting. Either of you can start.' : `Nobody is acting. Turn on your ${device} when you want to take a turn.`;
  }

  function showChip() {
    const { phase, acting, turns } = page.state;
    if (!reachable) return setChip('No answer', 'off');
    if (mine !== null) return setChip('Recording', 'rec');
    if (starting || phase === 'recording') return setChip(acting && acting !== side ? 'Their turn' : 'Starting', 'busy');
    if (phase === 'review') return acting === side ? setChip('Your check', 'busy') : setChip('Waiting', 'wait');
    if (phase !== 'idle') return setChip('Working', 'busy');
    const last = turns.at(-1);
    return last && last.status === 'completed' ? setChip('Done', 'good') : setChip('Idle', '');
  }

  function errorText() {
    if (localError) return localError;
    const last = page.state.turns.at(-1);
    if (!last) return '';
    const left = last.not_deleted ? ' An uploaded recording may not have been deleted; see the saved record.' : '';
    if (last.status === 'failed' && last.error) return `${last.error.step}: ${last.error.message} (${last.error.code})${left}`;
    return left.trim();
  }

  function renderSteps() {
    const rows = [];
    page.state.turns.forEach((turn) => turn.steps.forEach((step) => {
      const money = step.status === 'not_run' ? '-' : step.estimated_cost_usd === null ? 'unknown' : `$${step.estimated_cost_usd.toFixed(4)}`;
      rows.push([turn.turn, step.label, RESULTS[step.status], step.duration_ms === null ? '-' : `${(step.duration_ms / 1000).toFixed(1)} s`,
        step.billed_seconds === null ? '-' : step.billed_seconds.toFixed(1), money]);
    }));
    $('steps').replaceChildren(...rows.map((cells) => {
      const row = document.createElement('tr');
      row.append(...cells.map((cell) => Object.assign(document.createElement('td'), { textContent: cell })));
      return row;
    }));
    const total = `$${page.state.estimated_cost_usd.toFixed(4)}${page.state.cost_is_complete ? '' : ' or more, because some costs are unknown'}`;
    setText('cost', page.config.mode === 'mock' ? `Nothing was charged. At the live rates, these made-up lengths would cost ${total}.`
      : `Estimated total: ${total}. The Sign-Speak account shows the real charge.`);
  }

  function renderHistory() {
    const lines = page.state.turns.filter((t) => t.text).map((t) => `${WHO[t.side]}: ${t.text}`);
    if ([...$('history').children].map((e) => e.textContent).join('\n') === lines.join('\n')) return;
    $('history').replaceChildren(...lines.map((line) => Object.assign(document.createElement('li'), { textContent: line })));
  }

  function render() {
    if (!page.config || !page.state) return;
    const { phase, acting, live_turns_left: left } = page.state;
    const focused = document.activeElement;
    setText('status', statusText());
    showChip();
    $('status').classList.toggle('recording', mine !== null);
    const problem = errorText();
    setText('error', problem);
    $('error').hidden = !problem;
    $('consent').hidden = capture.on;
    $('btn-connect').disabled = busy || capture.on;
    $('btn-off').disabled = !capture.on;
    $('btn-start').disabled = busy || !reachable || !capture.on || phase !== 'idle' || left === 0;
    $('btn-stop').disabled = busy || mine === null;
    $('btn-cancel').disabled = busy || !(mine !== null || (acting === side && (phase === 'working' || phase === 'speaking')));
    onState(page.state, { capture, busy });
    // Keyboard users lose their place when the button they pressed is turned
    // off, so move to the next thing to do, or wait on the status line until
    // there is one. Approve is never chosen for them.
    const waiting = parked && focused === $('status');
    if (waiting || (focused && focused !== document.body && (focused.disabled || !focused.offsetParent))) {
      const next = ['btn-stop', 'review-draft', 'btn-start', 'btn-cancel', 'btn-connect'].map($)
        .find((e) => e && !e.disabled && e.offsetParent);
      parked = !next;
      if (next) next.focus();
      else if (!waiting) { $('status').tabIndex = -1; $('status').focus(); }
    }
  }
  page.render = render;

  let polling = null;
  function poll() {
    polling = polling || (async () => {
      const before = page.state && page.state.version;
      try {
        const answer = await fetch(`/state/${side}`);
        if (answer.status === 401) window.location.reload(); // it restarted and asks for the access code again
        if (!answer.ok) throw new Error();
        page.state = await answer.json();
        reachable = true;
      } catch {
        reachable = false;
      }
      polling = null;
      if (page.state && page.state.version !== before) { renderSteps(); renderHistory(); }
      render();
    })();
    return polling;
  }

  function showMode() {
    const banner = $('mode-banner');
    if (page.config.separate_visitors) {
      setText('sharing', `Only this browser can see this conversation, so open both pages in it. ${page.config.mode === 'mock'
        ? 'Its text is not saved' : 'Its text is saved on the computer that runs this app'}, and it closes 30 minutes after you close the pages.`);
    }
    setBadge(page.config.mode);
    if (page.config.mode === 'mock') {
      banner.className = 'banner mock';
      banner.textContent = 'MOCK MODE: a test. The answers are fixed samples; nothing is recognized, signed or spoken.';
      $('consent-text').textContent = mock;
    } else {
      banner.className = 'banner live';
      banner.textContent = `LIVE: Sign-Speak does each step, and it can be wrong. This server allows at most ${page.config.max_live_turns} live turns.`;
      $('consent-text').textContent = live;
    }
  }

  page.run = async () => {
    try {
      page.config = await (await fetch('/config')).json();
    } catch {
      setText('status', 'The app is not answering. Start it and reload this page.');
      return;
    }
    showMode();
    $('btn-connect').addEventListener('click', connect);
    $('btn-off').addEventListener('click', off);
    $('btn-start').addEventListener('click', start);
    $('btn-stop').addEventListener('click', stop);
    $('btn-cancel').addEventListener('click', cancel);
    window.addEventListener('pagehide', () => {
      const turn = mine === null ? claimed : mine;
      if (turn !== null) fetch(`/turns/${turn}/cancel`, { method: 'POST', keepalive: true });
    });
    await poll();
    setInterval(() => {
      if (mine !== null && Date.now() >= stopAt) stop();
      if (!busy) poll();
    }, POLL_MS);
  };
  return page;
}
