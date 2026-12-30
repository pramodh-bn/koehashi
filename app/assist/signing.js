// Live signing for the Assist page: the camera, one Sign-Speak session and its
// recordings. It uses the same call and the same rules as the real-time page.
// It only hands over text that recognition returned, and never makes any up.

import * as session from '/realtime-state.js';
import { CallError, RealtimeCall } from '/realtime-call.js';

const { PHASES } = session;
const ACK_MS = 8000;
const FINAL_TEXT_MS = 30000;

export class Signing {
  // callbacks: onChange(), onCamera(stream or null), onText(text), onProblem(code, message), track(event, fields)
  constructor({ config, callFetch, onChange, onCamera, onText, onProblem, track }) {
    Object.assign(this, { config, callFetch, onChange, onCamera, onText, onProblem, track });
    this.state = session.initialState();
    this.call = null;
    this.endsAt = 0;
    this.granted = false; // the server opened the session of this call
  }

  get phase() { return this.state.phase; }
  get interim() { return this.state.interim; }
  get isOpen() { return !!this.call; }
  get isReady() { return !!this.call && session.canSign(this.state); }
  get isBusy() { return [PHASES.ARMING, PHASES.SIGNING, PHASES.FINISHING].includes(this.phase); }

  async connect() {
    if (this.call) return;
    this.track('consent.given');
    const mine = (action) => (...args) => { if (this.call === opening) action(...args); };
    const opening = new RealtimeCall({
      callsUrl: this.config.calls_url,
      callFetch: this.callFetch,
      onCamera: mine((stream) => this.onCamera(stream)),
      onRetry: () => {},
      onAvatar: () => {}, // the desk's replies are text and reviewed clips
      onHttp: mine((step, status) => { if (step === 'session_request') this.granted = status === 200; }),
      onEvent: mine((event) => this.#receive(event)),
      onClosed: mine((err) => this.#fail(err)),
    });
    this.call = opening; // set before any await, so a double click cannot open two
    this.#set(session.connect(session.initialState()));
    try {
      if (!await this.#takeLock()) throw new CallError('already_open', 'A live session is already open in another tab. End it first.');
      if (this.call !== opening) return;
      await opening.start();
      if (this.call === opening) this.endsAt = Date.now() + this.config.max_session_seconds * 1000;
    } catch (err) {
      if (this.call !== opening) return;
      if (/^camera_/.test(err.code)) this.track('device.failed');
      this.#fail(err);
    }
  }

  start() {
    if (!this.isReady || !this.call.send('slr.start')) return false;
    this.track('record.start');
    this.#set(session.startSigning(this.state));
    return true;
  }

  stop() {
    if (this.phase !== PHASES.SIGNING || !this.call.send('slr.stop')) return;
    this.track('record.stop');
    this.#set(session.stopSigning(this.state));
  }

  close(reason = 'ended_by_user') {
    const closing = this.call;
    if (!closing) return;
    if (this.granted) this.track('realtime.session_closed', { reason });
    this.call = null;
    this.granted = false;
    this.endsAt = 0;
    this.onCamera(null);
    if (this.release) { this.release(); this.release = null; }
    closing.hangUp();
    this.#set(session.initialState());
  }

  get secondsLeft() { return this.endsAt ? Math.max(0, Math.ceil((this.endsAt - Date.now()) / 1000)) : null; }

  closeIfOver() {
    if (this.secondsLeft === 0) this.#fail({ code: 'time_limit', message: 'The session reached its time limit and was closed.' });
  }

  #fail(err) {
    const code = err.code || 'call_failed';
    this.close(code);
    this.onProblem(code, err.message);
  }

  #receive(event) {
    const before = this.state;
    const next = session.onServerEvent(before, event);
    if (event.type === 'session.ended' || (event.type === 'error' && event.fatal === true)) {
      this.#fail(next.error || { code: event.reason || 'closed', message: 'The Sign-Speak session ended.' });
      return;
    }
    if (next.review && !before.review) { // the card takes over from here
      this.#set(session.discard(next, true));
      this.onText(next.review.raw);
      return;
    }
    this.#set(next);
    if (next.error && next.error !== before.error) this.onProblem(next.error.code, next.error.message);
  }

  #set(next) {
    const changed = next.phase !== this.state.phase;
    this.state = next;
    if (changed) this.#armTimer();
    this.onChange();
  }

  #armTimer() {
    clearTimeout(this.timer);
    const late = (code, message) => () => {
      this.#set(session.stepTimedOut(this.state, code, message));
      this.onProblem(code, message);
    };
    if (this.phase === PHASES.ARMING) this.timer = setTimeout(late('start_timeout', 'Recognition did not start.'), ACK_MS);
    else if (this.phase === PHASES.SIGNING) this.timer = setTimeout(() => this.stop(), this.config.max_utterance_seconds * 1000);
    else if (this.phase === PHASES.FINISHING) this.timer = setTimeout(late('result_timeout', 'No text arrived.'), FINAL_TEXT_MS);
  }

  // One session at a time in this browser, across tabs and with the real-time page.
  #takeLock() {
    if (!navigator.locks) return Promise.resolve(true);
    return new Promise((resolve) => {
      navigator.locks.request('koehashi-live-session', { ifAvailable: true }, (lock) => {
        if (!lock) { resolve(false); return undefined; }
        return new Promise((release) => { this.release = release; resolve(true); });
      });
    });
  }
}
