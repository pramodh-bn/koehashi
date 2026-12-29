// What happened in each session, for the file the user can save.
//
// Only listed fields are copied, never whole events, so video, keys, session
// credentials and network addresses cannot end up in the file.

const MAX_EVENTS = 5000;

// Short identifiers and codes only. Anything shaped like a credential is dropped.
const token = (value) =>
  (typeof value === 'string' && /^[\w.:-]{1,80}$/.test(value) && !value.includes('s8k_') ? value : undefined);
const number = (value) => (typeof value === 'number' && Number.isFinite(value) ? value : undefined);

export function createEvidence(clock = Date.now) {
  const sessions = [];
  const events = [];
  const errors = [];
  let dropped = 0;
  const now = () => new Date(clock()).toISOString();
  const evidence = { version: 0 }; // rises with every change, to spot unsaved ones

  evidence.changed = () => { evidence.version += 1; };

  // One connection attempt. It still accepts entries after close(), because the
  // answer to the hang-up arrives later.
  evidence.open = () => {
    const session = {
      session: sessions.length + 1, started_at: now(), ended_at: null, end: null, opened: false, usage_seconds: null,
    };
    sessions.push(session);
    const add = (entry) => {
      if (events.length < MAX_EVENTS) events.push({ session: session.session, at: now(), ...entry });
      else dropped += 1;
      evidence.changed();
    };
    evidence.changed();
    return {
      sent: (type, id) => add({ from: 'page', event: token(type), event_id: token(id) }),
      received: (event) => {
        const seconds = number(event.usage && event.usage.input_seconds);
        if (seconds !== undefined) session.usage_seconds = seconds;
        add({
          from: 'sign-speak',
          event: token(event.type) || 'unreadable',
          item_id: token(event.item_id),
          client_event_id: token(event.client_event_id),
          code: token(event.error && event.error.code),
          fatal: event.fatal === true ? true : undefined,
          reason: token(event.reason),
          status: token(event.status),
          queue_position: number(event.queue_position),
          input_seconds: seconds,
        });
      },
      // step: session_request (this app's server), call or hang_up (Sign-Speak)
      http: (step, status) => {
        if (step === 'call' && status === 201) session.opened = true;
        add({ from: 'http', event: `http.${step}`, http_status: status || 'no_answer' });
      },
      // message is this page's own wording, never text from Sign-Speak
      error: (err, reason) => {
        errors.push({
          session: session.session, at: now(), code: token(err.code), message: err.message,
          fatal: err.fatal === true, reason: token(reason),
        });
        evidence.changed();
      },
      close: (reason) => {
        if (session.ended_at) return;
        session.ended_at = now();
        session.end = token(reason);
        evidence.changed();
      },
    };
  };

  evidence.build = ({ config, state, measured }) => {
    const used = sessions.map((s) => s.usage_seconds).filter((s) => s !== null);
    const records = [...state.records];
    if (state.review) records.push({ ...state.review, status: 'not_decided', approved: null });
    return {
      schema: 'koehashi-session-record',
      version: 1,
      exported_at: now(),
      mode: config.mode,
      mock: config.mode === 'mock',
      model: config.model,
      avatar: config.avatar,
      usage_seconds: used.length ? used.reduce((a, b) => a + b, 0) : null, // all sessions below
      sessions,
      records: records.map((r) => ({
        item_id: r.itemId,
        status: r.status,
        recognized: r.raw,
        approved: r.approved,
        model: r.model,
        relative_score: r.confidence,
        segments: r.segments.map((s) => ({
          start: number(s && s.start), end: number(s && s.end), text: String((s && s.text) ?? ''),
        })),
        ms_from_stop_to_final_text: measured.get(r.itemId) ?? null,
      })),
      replies: state.replies.map((r) => ({ text: r.text, avatar_request_id: r.eventId })),
      errors,
      events,
      events_dropped: dropped,
    };
  };
  return evidence;
}
