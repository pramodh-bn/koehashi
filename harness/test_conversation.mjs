// Run: node --test harness/test_conversation.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import * as c from '../stage-6/static/conversation.js';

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
