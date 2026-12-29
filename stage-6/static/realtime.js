// One Sign-Speak real-time call over WebRTC.
// Contract: https://docs.sign-speak.com/guides/realtime.md

const RETRYABLE = new Set([429, 500, 503]);
const MAX_ATTEMPTS = 3;
const MAX_WAIT_MS = 5000;
const ICE_GATHER_MS = 5000;
const OPEN_MS = 20000;

export class CallError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

const delay = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

// A camera that was just released can be missing or busy for a moment.
const CAMERA_RETRY_MS = [300, 700, 1000];

async function openCamera(isClosed) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } },
      });
    } catch (err) {
      const brief = err && ['NotFoundError', 'NotReadableError', 'AbortError'].includes(err.name);
      if (!brief || attempt === CAMERA_RETRY_MS.length || isClosed()) throw cameraError(err);
      await delay(CAMERA_RETRY_MS[attempt]);
      if (isClosed()) throw cameraError(err);
    }
  }
}

function cameraError(err) {
  if (err && (err.name === 'NotAllowedError' || err.name === 'SecurityError')) {
    return new CallError('camera_blocked', 'Camera access was not allowed. Allow it in the browser and try again.');
  }
  if (err && (err.name === 'NotFoundError' || err.name === 'OverconstrainedError')) {
    return new CallError('camera_missing', 'No camera was found.');
  }
  return new CallError('camera_failed', 'The camera could not be started. Another app may be using it.');
}

// Waits until all network candidates are known, so none need sending later.
function gathered(pc) {
  if (pc.iceGatheringState === 'complete') return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ICE_GATHER_MS);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') { clearTimeout(timer); resolve(); }
    });
  });
}

export class RealtimeCall {
  // callbacks: onCamera(stream), onRetry(attempt, attempts), onEvent(event), onClosed(CallError),
  // onAvatar(stream), onHttp(step, status or 0 when there was no answer)
  constructor({ callsUrl, callFetch, onCamera, onRetry, onEvent, onClosed, onAvatar, onHttp }) {
    this.callsUrl = callsUrl;
    this.callFetch = callFetch || ((url, init) => window.fetch(url, init));
    this.onCamera = onCamera;
    this.onRetry = onRetry;
    this.onEvent = onEvent;
    this.onClosed = onClosed;
    this.onAvatar = onAvatar;
    this.onHttp = onHttp;
    this.closed = false;
    this.stream = null;
    this.pc = null;
    this.channel = null;
    this.callUrl = null;
    this.secret = null;
  }

  // Throws CallError; everything already opened is closed first.
  async start() {
    try {
      await this.#open();
    } catch (err) {
      const wasClosed = this.closed;
      await this.hangUp();
      if (wasClosed) return;
      throw err instanceof CallError ? err
        : new CallError('call_failed', 'The live connection could not be set up.');
    }
  }

  async #open() {
    // Camera first: the client secret expires quickly, and a visitor who
    // declines the camera must not cost a session.
    const stream = await openCamera(() => this.closed);
    this.stream = stream;
    if (this.closed) { this.#stopCamera(); return; }
    // Unplugged, or taken away by the system: stop, so nobody signs to a dead
    // camera while the session keeps costing credit.
    stream.getVideoTracks().forEach((track) => track.addEventListener('ended', () => this.#lost(
      new CallError('camera_lost', 'The camera stopped working. Check it and start again.'),
    )));
    this.onCamera(stream);

    const session = await this.#mint();
    if (this.closed) return;
    this.secret = session.client_secret.value;

    const pc = new RTCPeerConnection({ iceServers: session.ice_servers });
    this.pc = pc;
    this.channel = pc.createDataChannel('sign-speak-events');
    this.channel.onmessage = (message) => this.#receive(message.data);
    this.channel.onclose = () => this.#lost();
    pc.onconnectionstatechange = () => { if (pc.connectionState === 'failed') this.#lost(); };
    // The avatar comes back on the video section, when the session has one.
    pc.ontrack = ({ track }) => {
      if (track.kind === 'video' && !this.closed) this.onAvatar(new MediaStream([track]));
    };
    // The server reads the first media section as audio and the second as
    // video. No microphone is used, so the audio section carries nothing.
    pc.addTransceiver('audio');
    stream.getVideoTracks().forEach((track) => pc.addTrack(track, stream));

    await pc.setLocalDescription(await pc.createOffer());
    await gathered(pc);
    if (this.closed) return;
    const answer = await this.#postOffer(pc.localDescription.sdp);
    if (this.closed) { this.#deleteCall(); return; }
    await pc.setRemoteDescription({ type: 'answer', sdp: answer });
    this.openTimer = setTimeout(() => {
      if (this.channel.readyState !== 'open') this.#lost();
    }, OPEN_MS);
  }

  async #mint() {
    let res;
    let body;
    try {
      res = await window.fetch('/realtime/session', { method: 'POST' });
      this.onHttp('session_request', res.status);
      body = await res.json();
    } catch (err) {
      if (!res) this.onHttp('session_request', 0);
      throw new CallError('server_unreachable', 'This app\'s server did not answer.');
    }
    if (!res.ok) {
      const error = (body && body.error) || {};
      throw new CallError(error.code || 'session_failed', error.message || 'A session could not be opened.');
    }
    return body;
  }

  async #postOffer(sdp) {
    for (let attempt = 1; ; attempt += 1) {
      let res;
      try {
        res = await this.callFetch(this.callsUrl, {
          method: 'POST',
          headers: { Authorization: `Bearer ${this.secret}`, 'Content-Type': 'application/sdp' },
          body: sdp,
        });
      } catch (err) {
        this.onHttp('call', 0);
        throw new CallError('call_unreachable', 'Sign-Speak could not be reached.');
      }
      this.onHttp('call', res.status);
      if (res.status === 201) {
        this.#setCallUrl(res.headers.get('Location'));
        return res.text();
      }
      let code = '';
      try { code = (await res.json()).error.code; } catch (err) { /* no usable body */ }
      const retryAfter = Number(res.headers.get('Retry-After'));
      const wait = retryAfter > 0 ? retryAfter * 1000 : 500 * 2 ** (attempt - 1);
      const transient = RETRYABLE.has(res.status) && code !== 'quota_exceeded';
      if (!transient || attempt === MAX_ATTEMPTS || wait > MAX_WAIT_MS) {
        throw new CallError(`call_refused_${res.status}`, transient
          ? 'Sign-Speak is busy right now. Try again shortly.'
          : 'Sign-Speak did not accept the call.');
      }
      this.onRetry(attempt + 1, MAX_ATTEMPTS);
      await delay(wait);
      if (this.closed) throw new CallError('closed', 'The session was closed.');
    }
  }

  // The client secret is only ever sent to the address the calls go to.
  #setCallUrl(location) {
    if (!location) return;
    const url = new URL(location, this.callsUrl);
    if (url.origin === new URL(this.callsUrl).origin) this.callUrl = url.href;
  }

  #receive(data) {
    let event;
    try { event = JSON.parse(data); } catch (err) { return; }
    if (!event || typeof event.type !== 'string' || this.closed) return;
    if (event.type === 'session.created' && !this.callUrl
        && event.session && /^call_[\w-]+$/.test(event.session.id)) {
      // Used when the browser may not read the Location header.
      this.#setCallUrl(`${this.callsUrl}/${event.session.id}`);
    }
    this.onEvent(event);
  }

  // Returns the event's id, or null when it could not be sent.
  send(type, fields = {}) {
    if (this.closed || !this.channel || this.channel.readyState !== 'open') return null;
    const id = crypto.randomUUID();
    this.channel.send(JSON.stringify({ ...fields, type, event_id: id }));
    return id;
  }

  #lost(err = new CallError('connection_lost', 'The live connection was lost.')) {
    if (this.closed) return;
    this.hangUp();
    this.onClosed(err);
  }

  #stopCamera() {
    if (this.stream) this.stream.getTracks().forEach((track) => track.stop());
  }

  async #deleteCall() {
    if (!this.callUrl) return;
    const url = this.callUrl;
    this.callUrl = null;
    try {
      // keepalive lets this finish when the page is being closed.
      const res = await this.callFetch(url, {
        method: 'DELETE', headers: { Authorization: `Bearer ${this.secret}` }, keepalive: true,
      });
      this.onHttp('hang_up', res.status);
    } catch (err) {
      this.onHttp('hang_up', 0);
      // Closing the peer connection below also ends the session.
    }
  }

  // Safe to call at any time and more than once.
  async hangUp() {
    if (this.closed) return;
    this.closed = true;
    clearTimeout(this.openTimer);
    this.#stopCamera();
    const deleted = this.#deleteCall();
    if (this.channel) this.channel.close();
    if (this.pc) this.pc.close();
    // The secret is kept: a call still being answered needs it to be deleted.
    await deleted;
  }
}
