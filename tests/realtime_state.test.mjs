// Rules of the real-time page. Run: node --test tests/realtime_state.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import * as c from '../app/static/realtime-state.js';
import { createEvidence } from '../app/static/realtime-record.js';

const on = (state, ...events) => events.reduce(c.onServerEvent, state);
const ready = () => on(c.connect(c.initialState()), { type: 'session.created' }, { type: 'session.admitted' });
const signing = () => on(c.startSigning(ready()), { type: 'slr.started' });
const done = (text, extra) => ({ type: 'slr.transcript.done', item_id: 'i1', model: 'm', text, segments: [], ...extra });

test('signing is impossible until the session is admitted', () => {
  let s = on(c.connect(c.initialState()), { type: 'session.waiting', queue_position: 2 });
  assert.equal(s.phase, 'waiting');
  assert.equal(s.queuePosition, 2);
  assert.equal(c.startSigning(s), s);
  s = on(s, { type: 'session.waiting', queue_position: null });
  assert.equal(s.queuePosition, null);
  assert.equal(on(s, { type: 'session.admitted' }).phase, 'ready');
});

test('a delta replaces the text so far', () => {
  const s = on(signing(), { type: 'slr.transcript.delta', item_id: 'i1', text: 'one' },
    { type: 'slr.transcript.delta', item_id: 'i1', text: 'one two' });
  assert.equal(s.interim, 'one two');
});

test('final text works whether it comes before or after slr.stopped', () => {
  for (const events of [[{ type: 'slr.stopped' }, done('hi')], [done('hi'), { type: 'slr.stopped' }]]) {
    const s = on(c.stopSigning(signing()), ...events);
    assert.equal(s.phase, 'review');
    assert.equal(s.review.raw, 'hi');
  }
});

test('events for a finished or different utterance are ignored', () => {
  let s = on(c.stopSigning(signing()), done('first'));
  s = c.approve(s, true);
  s = on(c.startSigning(s), { type: 'slr.started' });
  assert.equal(on(s, done('late copy')).phase, 'signing');
  s = on(s, { type: 'slr.transcript.delta', item_id: 'i2', text: 'second' });
  assert.equal(on(s, { type: 'slr.transcript.done', item_id: 'other', text: 'x' }).phase, 'signing');
  assert.equal(on(s, { type: 'slr.transcript.done', item_id: 'i2', text: 'second' }).review.raw, 'second');
});

test('transcripts outside an utterance never create text', () => {
  const s = ready();
  assert.equal(on(s, done('stray')), s);
  assert.equal(on(s, { type: 'slr.transcript.delta', item_id: 'z', text: 'stray' }), s);
});

test('raw and approved text are kept separately', () => {
  let s = on(c.stopSigning(signing()), done('raw text', { confidence: 0.65 }));
  s = c.approve(c.edit(s, '  fixed text '), true);
  assert.equal(s.records[0].raw, 'raw text');
  assert.equal(s.records[0].approved, 'fixed text');
  assert.equal(s.phase, 'ready');
});

test('discarded text is recorded as discarded and never approved', () => {
  const s = c.discard(on(c.stopSigning(signing()), done('oops')), true);
  assert.deepEqual([s.records[0].status, s.records[0].approved, s.records[0].raw], ['discarded', null, 'oops']);
});

test('blank text cannot be approved', () => {
  const s = on(c.stopSigning(signing()), done(''));
  assert.equal(c.canApprove(s), false);
  assert.equal(c.approve(s, true), s);
  assert.equal(c.canApprove(c.edit(s, '   ')), false);
});

test('confidence is only shown when it was sent', () => {
  assert.equal(on(c.stopSigning(signing()), done('a')).review.confidence, null);
  assert.equal(on(c.stopSigning(signing()), done('a', { confidence: null })).review.confidence, null);
  assert.equal(on(c.stopSigning(signing()), done('a', { confidence: 0 })).review.confidence, 0);
});

test('a fatal error ends the session and session.ended keeps its reason', () => {
  const s = on(signing(), { type: 'error', fatal: true, error: { code: 'quota_exceeded' } },
    { type: 'session.ended', reason: 'quota_exceeded' });
  assert.equal(s.phase, 'idle');
  assert.equal(s.error.code, 'quota_exceeded');
  assert.equal(s.review, null);
  assert.deepEqual(s.records, []);
});

test('text under review survives the session ending', () => {
  let s = on(c.stopSigning(signing()), done('keep me'), { type: 'session.ended', reason: 'worker_error' });
  assert.equal(s.phase, 'review');
  s = c.approve(s, false);
  assert.equal(s.phase, 'idle');
  assert.equal(s.records[0].approved, 'keep me');
});

test('a non-fatal error returns an interrupted step to ready', () => {
  const error = { type: 'error', error: { code: 'invalid_event' } };
  assert.equal(on(c.startSigning(ready()), error).phase, 'ready');
  assert.equal(on(c.stopSigning(signing()), error).phase, 'ready');
  assert.equal(on(signing(), error).phase, 'signing');
  assert.equal(on(signing(), error).error.fatal, false);
});

test('a timed-out step returns to ready and late text is ignored', () => {
  const s = c.stepTimedOut(c.stopSigning(signing()), 'result_timeout', 'm');
  assert.equal(s.phase, 'ready');
  assert.equal(on(s, done('late')).phase, 'ready');
});

test('unknown, malformed and odd events are harmless', () => {
  const s = signing();
  for (const e of [undefined, null, {}, { type: 'new.event' }, { type: 'usage.update' }, { type: 'usage.update', usage: { input_seconds: 'x' } }]) {
    assert.equal(c.onServerEvent(s, e), s);
  }
  assert.equal(on(s, { type: 'error' }).error.code, 'unknown_error');
  assert.equal(on(s, { type: 'usage.update', usage: { input_seconds: 3.333 } }).usageSeconds, 3.333);
});

const asked = () => c.reply(ready(), ' Hello there. ', 'r1');
const started = (item, text = 'x', extra) => ({ type: 'slg.render.started', item_id: item, text, ...extra });
const finished = (item, status = 'completed') => ({ type: 'slg.render.done', item_id: item, status });

test('a reply goes to the avatar only when one was asked, and is kept whole', () => {
  assert.deepEqual(asked().replies, [{ text: 'Hello there.', eventId: 'r1' }]);
  assert.equal(asked().avatar.status, 'sent');
  assert.equal(c.reply(ready(), 'Hi').avatar.status, 'idle');
  for (const bad of ['  ', 'x'.repeat(c.MAX_REPLY + 1)]) {
    const s = ready();
    assert.equal(c.reply(s, bad, 'r'), s);
  }
});

test('avatar status follows slg events, sentence by sentence', () => {
  let s = on(asked(), started('a', 'Hello'));
  assert.deepEqual([s.avatar.status, s.avatar.text], ['signing', 'Hello']);
  s = on(s, started('b', 'there.'), finished('a'));
  assert.deepEqual([s.avatar.status, s.avatar.text], ['signing', 'there.'], 'done for a does not end b');
  s = on(s, finished('b'));
  assert.equal(s.avatar.status, 'signed');
  assert.equal(c.avatarMayContinue(s), true);
  assert.equal(c.avatarMayContinue(on(asked(), started('a', 'Hello there.'), finished('a'))), false);
});

test('avatar events nobody asked for claim nothing', () => {
  assert.equal(on(ready(), started('a'), finished('a')).avatar.status, 'idle');
  assert.equal(on(asked(), started('a', 'x', { client_event_id: 'older' })).avatar.status, 'sent');
});

test('stopping, and a newer reply replacing an older one', () => {
  const signingNow = on(asked(), started('a'));
  assert.equal(on(c.stopAvatar(signingNow), finished('a', 'canceled'), { type: 'slg.canceled' }).avatar.status, 'stopped');
  assert.equal(on(c.stopAvatar(asked()), { type: 'slg.canceled' }).avatar.status, 'stopped');
  const s = on(c.reply(signingNow, 'Newer', 'r2'), finished('a', 'canceled'), { type: 'slg.canceled' });
  assert.equal(s.avatar.status, 'sent', 'the end of the old reply does not end the new one');
  assert.equal(on(s, started('n')).avatar.status, 'signing');
});

test('avatar and signing errors do not disturb each other', () => {
  const error = (id) => ({ type: 'error', client_event_id: id, error: { code: 'invalid_event' } });
  const both = c.reply(c.stopSigning(signing()), 'Hi', 'r1');
  let s = on(both, error('r1'));
  assert.deepEqual([s.avatar.status, s.phase, s.error.fatal], ['failed', 'finishing', false]);
  s = on(both, error('signing-event'));
  assert.deepEqual([s.avatar.status, s.phase], ['sent', 'ready']);
  assert.equal(on(asked(), error(null)).avatar.status, 'failed');
});

test('the avatar state never outlives the session', () => {
  const s = on(asked(), started('a'), { type: 'session.ended', reason: 'worker_error' });
  assert.equal(s.avatar.status, 'ended');
  assert.equal(c.connect(s).avatar.status, 'idle');
});

test('the saved record copies listed fields only', () => {
  let now = 0;
  const evidence = createEvidence(() => { now += 1000; return now; });
  const rec = evidence.open();
  rec.http('call', 201);
  rec.received({ type: 'session.created', client_secret: 's8k_cs_x', session: { id: 'call_1', ice: 'turn:u' } });
  rec.received({ type: 's8k_cs_x', item_id: 'has space', reason: 's8k_cs_y', event_id: 'e' });
  rec.received({ type: 'usage.update', usage: { input_seconds: 3.333 } });
  rec.sent('slr.start', 'id-1');
  rec.close('hung_up');
  rec.http('hang_up', 200);
  const out = evidence.build({ config: { mode: 'live', model: 'm', avatar: true }, state: c.initialState(), measured: new Map() });
  assert.deepEqual([out.mock, out.mode, out.usage_seconds, out.sessions[0].opened, out.sessions[0].end],
    [false, 'live', 3.333, true, 'hung_up']);
  assert.deepEqual(out.events.map((e) => e.event),
    ['http.call', 'session.created', 'unreadable', 'usage.update', 'slr.start', 'http.hang_up']);
  assert.ok(out.events.every((e) => !Number.isNaN(Date.parse(e.at))));
  assert.doesNotMatch(JSON.stringify(out), /s8k_|turn:|call_1|has space/);
});
