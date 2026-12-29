// Conversation state, with no DOM and no network so it can be tested alone.
//
// Rules it enforces:
// - Recognized text comes only from slr.transcript.* events.
// - Nothing reaches the hearing person until the signer approves it.
// - What IRIS returned and what the signer approved are kept separately.
// - Only the hearing person's reply is ever given to the avatar, and what the
//   page says about the avatar comes only from slg.* events.

export const PHASES = {
  IDLE: 'idle', // no session
  CONNECTING: 'connecting',
  WAITING: 'waiting', // Sign-Speak's waiting room
  READY: 'ready',
  ARMING: 'arming', // slr.start sent, not acknowledged yet
  SIGNING: 'signing',
  FINISHING: 'finishing', // slr.stop sent, final text not here yet
  REVIEW: 'review', // the signer decides
};

const IN_SESSION = new Set(['waiting', 'ready', 'arming', 'signing', 'finishing', 'review']);

const ERROR_TEXT = {
  quota_exceeded: 'The Sign-Speak usage quota has been reached.',
  insufficient_credits: 'The Sign-Speak account has no credit available.',
  account_suspended: 'The Sign-Speak account is suspended.',
  session_expired: 'Sign-Speak ended the session at its time limit.',
  waiting_timeout: 'No recognition slot became free in time.',
  internal_error: 'Sign-Speak had an internal problem.',
  session_waiting: 'Recognition has not been admitted yet.',
};

export const MAX_REPLY = 1000;

const NO_AVATAR = { status: 'idle', text: '', itemId: null, eventId: null, asked: '' };
const AVATAR_BUSY = new Set(['sent', 'late', 'signing', 'stopping']);
export const avatarBusy = (state) => AVATAR_BUSY.has(state.avatar.status);
// Sign-Speak signs sentence by sentence and does not say which one is last, so
// after a sentence that is not the whole reply there may be more to come.
export const avatarMayContinue = (state) => avatarBusy(state)
  || (state.avatar.status === 'signed' && state.avatar.text !== state.avatar.asked);

const END_TEXT = {
  hung_up: 'The session was closed.',
  expired: ERROR_TEXT.session_expired,
  waiting_timeout: ERROR_TEXT.waiting_timeout,
  quota_exceeded: ERROR_TEXT.quota_exceeded,
  worker_error: 'The Sign-Speak session stopped unexpectedly.',
};

export function initialState() {
  return {
    phase: PHASES.IDLE,
    queuePosition: null,
    itemId: null,
    interim: '',
    review: null, // { itemId, raw, model, segments, confidence, draft }
    records: [], // finished utterances: { ...review, status, approved }
    replies: [], // hearing person's replies: { text, eventId: slg.render id or null }
    // status: idle, sent, late, signing, signed, stopping, stopped, failed, ended
    avatar: NO_AVATAR, // text and itemId: the sentence being signed; asked: the whole reply
    usageSeconds: null,
    error: null, // { code, message, fatal }
  };
}

export const inSession = (state) => IN_SESSION.has(state.phase);
export const canSign = (state) => state.phase === PHASES.READY;
export const canApprove = (state) =>
  state.phase === PHASES.REVIEW && state.review.draft.trim() !== '';

const text = (value) => (typeof value === 'string' ? value : '');

function close(state, error) {
  // Text still under review stays on screen: the session is over, but the
  // signer's words are not lost and can still be approved.
  const keep = state.phase === PHASES.REVIEW;
  return {
    ...state,
    phase: keep ? PHASES.REVIEW : PHASES.IDLE,
    queuePosition: null,
    itemId: null,
    interim: '',
    error: error || state.error,
    avatar: avatarBusy(state) ? { ...NO_AVATAR, status: 'ended' } : state.avatar,
  };
}

// Events from Sign-Speak.
export function onServerEvent(state, event) {
  const { phase } = state;
  switch (event && event.type) {
    case 'session.waiting':
      if (phase !== PHASES.CONNECTING && phase !== PHASES.WAITING) return state;
      return {
        ...state,
        phase: PHASES.WAITING,
        queuePosition: Number.isInteger(event.queue_position) ? event.queue_position : null,
      };
    case 'session.admitted':
      if (phase !== PHASES.CONNECTING && phase !== PHASES.WAITING) return state;
      return { ...state, phase: PHASES.READY, queuePosition: null };
    case 'slr.started':
      return phase === PHASES.ARMING ? { ...state, phase: PHASES.SIGNING } : state;
    case 'slr.transcript.delta':
      // Each delta replaces the text so far; it is never appended.
      if (phase !== PHASES.SIGNING && phase !== PHASES.FINISHING) return state;
      if (state.records.some((r) => r.itemId === event.item_id)) return state;
      if (state.itemId && state.itemId !== event.item_id) return state;
      return { ...state, itemId: event.item_id, interim: text(event.text) };
    case 'slr.transcript.done':
      if (phase !== PHASES.SIGNING && phase !== PHASES.FINISHING) return state;
      if (state.records.some((r) => r.itemId === event.item_id)) return state;
      if (state.itemId && state.itemId !== event.item_id) return state;
      return {
        ...state,
        phase: PHASES.REVIEW,
        itemId: null,
        interim: '',
        review: {
          itemId: event.item_id,
          raw: text(event.text),
          model: text(event.model),
          segments: Array.isArray(event.segments) ? event.segments : [],
          confidence: typeof event.confidence === 'number' ? event.confidence : null,
          draft: text(event.text),
        },
      };
    case 'usage.update': {
      const seconds = event.usage && event.usage.input_seconds;
      return typeof seconds === 'number' ? { ...state, usageSeconds: seconds } : state;
    }
    case 'error': {
      const code = text(event.error && event.error.code) || 'unknown_error';
      const error = {
        code,
        message: ERROR_TEXT[code] || 'Sign-Speak reported a problem.',
        fatal: event.fatal === true,
      };
      if (error.fatal) return close(state, error);
      // An avatar problem must not interrupt signing, and the other way round.
      const waiting = phase === PHASES.ARMING || phase === PHASES.FINISHING;
      const forAvatar = event.client_event_id
        ? event.client_event_id === state.avatar.eventId : !waiting;
      if (forAvatar && avatarBusy(state)) {
        return {
          ...state,
          avatar: { ...NO_AVATAR, status: 'failed' },
          error: { ...error, message: 'The avatar could not sign the reply. The text is still shown.' },
        };
      }
      const interrupted = phase === PHASES.ARMING || phase === PHASES.FINISHING;
      return {
        ...state,
        error,
        phase: interrupted ? PHASES.READY : phase,
        itemId: interrupted ? null : state.itemId,
        interim: interrupted ? '' : state.interim,
      };
    }
    case 'session.ended': {
      const reason = text(event.reason);
      if (state.error && state.error.fatal) return close(state);
      if (reason === 'hung_up') return close(state);
      return close(state, {
        code: reason || 'session_ended',
        message: END_TEXT[reason] || 'The Sign-Speak session ended.',
        fatal: true,
      });
    }
    case 'slg.render.started':
      // A long reply is signed one sentence at a time, so this can repeat.
      if (!['sent', 'late', 'signing', 'signed'].includes(state.avatar.status)) return state;
      if (event.client_event_id && event.client_event_id !== state.avatar.eventId) return state;
      return {
        ...state,
        avatar: { ...state.avatar, status: 'signing', text: text(event.text), itemId: event.item_id },
      };
    case 'slg.render.done': {
      // A late event for an earlier sentence says nothing about this one.
      if (!state.avatar.itemId || state.avatar.itemId !== event.item_id) return state;
      const status = event.status === 'canceled' ? 'stopped' : 'signed';
      return { ...state, avatar: { ...state.avatar, status, itemId: null } };
    }
    case 'slg.canceled':
      return state.avatar.status === 'stopping'
        ? { ...state, avatar: { ...state.avatar, status: 'stopped', itemId: null } } : state;
    default:
      return state; // session.created, slr.stopped and anything newer
  }
}

// Actions taken on this page.
export const connect = (state) =>
  (state.phase === PHASES.IDLE
    ? { ...state, phase: PHASES.CONNECTING, error: null, usageSeconds: null, avatar: NO_AVATAR } : state);

export const startSigning = (state) =>
  (canSign(state)
    ? { ...state, phase: PHASES.ARMING, itemId: null, interim: '', error: null } : state);

export const stopSigning = (state) =>
  (state.phase === PHASES.SIGNING ? { ...state, phase: PHASES.FINISHING } : state);

export const edit = (state, draft) =>
  (state.phase === PHASES.REVIEW
    ? { ...state, review: { ...state.review, draft } } : state);

function finishReview(state, status, approved, sessionOpen) {
  return {
    ...state,
    phase: sessionOpen ? PHASES.READY : PHASES.IDLE,
    review: null,
    records: [...state.records, { ...state.review, status, approved }],
  };
}

export const approve = (state, sessionOpen) =>
  (canApprove(state)
    ? finishReview(state, 'approved', state.review.draft.trim(), sessionOpen) : state);

export const discard = (state, sessionOpen) =>
  (state.phase === PHASES.REVIEW ? finishReview(state, 'discarded', null, sessionOpen) : state);

// eventId: the slg.render event that carried this text, or null if none did.
export const askAvatar = (state, eventId, asked) =>
  ({ ...state, avatar: { ...NO_AVATAR, status: 'sent', eventId, asked } });

export function reply(state, message, eventId = null) {
  const words = message.trim();
  if (!words || words.length > MAX_REPLY) return state;
  const next = { ...state, replies: [...state.replies, { text: words, eventId }] };
  return eventId ? askAvatar(next, eventId, words) : next;
}

export const stopAvatar = (state) =>
  (avatarMayContinue(state) ? { ...state, avatar: { ...state.avatar, status: 'stopping' } } : state);

export const avatarLate = (state) =>
  (state.avatar.status === 'sent' ? { ...state, avatar: { ...state.avatar, status: 'late' } } : state);

// A step took too long: give up on that step but keep the session.
export const stepTimedOut = (state, code, message) =>
  (state.phase === PHASES.ARMING || state.phase === PHASES.FINISHING
    ? {
      ...state, phase: PHASES.READY, itemId: null, interim: '', error: { code, message, fatal: false },
    } : state);

export const sessionClosed = (state, error) => close(state, error);
