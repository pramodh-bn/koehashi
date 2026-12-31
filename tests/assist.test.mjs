// Rules of the Assist page: the desk, the review card, the clips and the replay.
// Run: node --test tests/assist.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import * as desk from '../app/assist/desk.js';
import * as f from '../app/assist/flow.js';
import { CLIPS, PREVIEW, PREVIEW_LABEL, whyNoClip } from '../app/assist/clips.js';
import { STEPS } from '../app/assist/replay.js';

const OLD = 'Wednesday, December 30, 2026, 9:00–11:00 AM Eastern Time (ET)';
const ONE = 'Saturday, January 2, 2027, 9:00–11:00 AM Eastern Time (ET)';
const TWO = 'Saturday, January 2, 2027, 2:00–4:00 PM Eastern Time (ET)';
const OFFERS = ['offer_1', 'offer_2'];

const say = (state, text) => f.approve(f.recognized(f.begin(f.next(state)), text));
const offered = () => say(f.initialState(), 'I want to change my delivery to Saturday.');
const chosen = (text = 'Saturday afternoon') => say(offered(), text);
const answer = (text, stage = 'request') => { const r = desk.understand(text, stage); return r.key || r.slot || r.kind; };

// ---- the desk

test('the slots and the booking are exact', () => {
  assert.deepEqual([desk.BOOKING, ...desk.SLOTS].map(desk.when), [OLD, ONE, TWO]);
  assert.equal(desk.ORDER, 'Order 4821');
});

test('a change to Saturday brings the offer', () => {
  for (const text of ['I want to change my delivery to Saturday.', 'Please reschedule to Saturday', 'change delivery saturday',
    'Can you move my package from Wednesday to Saturday?', 'Move order 4821 to January 2', 'I will not be home. Please change my delivery to Saturday.',
    'I need it on Saturday.', 'Saturday, please', '[MOCK] I want to change my delivery to Saturday.', 'Change my delivery to Saturday, January 2, 2027.', 'Change my delivery to Saturday the 2nd',
    'CHANGE MY DELIVERY TO SATURDAY AT 5 PM']) assert.equal(answer(text), 'offer', text);
});

test('another day is unavailable and is never turned into Saturday', () => {
  for (const text of ['I want to change my delivery to Sunday.', 'Change it to Tuesday', 'Sunday please', 'reschedule to January 5',
    'move my delivery to 1/9/2027', 'change my delivery to tomorrow', 'Change my delivery to February 2']) {
    assert.equal(answer(text), 'day_unavailable', text);
  }
  const s = say(f.initialState(), 'Change my delivery to Sunday');
  assert.deepEqual(s.desk.says, ['day_unavailable', ...OFFERS]);
  assert.deepEqual([s.desk.stage, s.desk.selected], ['choose', null]);
});

test('no day or an unclear day is asked again', () => {
  for (const text of ['I want to change my delivery.', 'Reschedule please', 'I need a different day', 'Change my delivery to Saturday or Sunday',
    'Change my delivery, not Saturday', 'I do not want Saturday, change it to Sunday', 'Change my delivery to next Saturday', 'Change it to next week',
    'maybe change my delivery to Saturday', 'change my delivery before Saturday', 'Change my delivery to Saturday January 9',
    'Change my delivery to Saturday the 9th', 'Change my delivery to Saturday but not the 2nd', 'Change my delivery to the 2nd or Saturday',
    'change my delivery to the 2nd', "I can't do Saturday, please change my delivery"]) assert.equal(answer(text), 'clarify_day', text);
});

test('anything else is not guessed', () => {
  for (const text of ['Hello', 'banana', 'yes', '5', '...', 'It arrived on Saturday', 'I do not want to change my delivery', 'Move order 9999 to Saturday',
    'I already changed my mind', 'Hello, this is sample text, not recognition.']) assert.equal(answer(text), 'clarify_intent', text);
  for (const text of ['Change my delivery address', 'Cancel my order', 'Where is my package?', 'I want a refund', 'Change my delivery to Saturday and my address']) {
    assert.equal(answer(text), 'out_of_scope', text);
    assert.equal(answer(text, 'choose'), 'out_of_scope', text);
  }
});

test('a selection needs exactly one slot', () => {
  for (const text of ['Option one', 'option 1', 'the first one', 'Saturday morning', 'In the morning, please.', '9 AM', '9 to 11', 'I want 9:00–11:00 AM',
    'Saturday, January 2, 9:00 a.m.', 'one', "9 o'clock", ONE, 'Yes, the morning works for me']) assert.equal(answer(text, 'choose'), 1, text);
  for (const text of ['Option two', 'slot 2', 'the second one', 'Saturday afternoon', '2 PM', 'between two and four in the afternoon', 'the afternoon one', '2', TWO,
    '[MOCK] Saturday afternoon, please.']) assert.equal(answer(text, 'choose'), 2, text);
});

test('an unclear or negated selection is asked again', () => {
  for (const text of ['Saturday', 'either', 'morning or afternoon', 'not the morning', 'Not the morning, the afternoon', 'morning no afternoon yes', "I can't do afternoon",
    'option 3', 'option one or two', '9 PM', '2 AM', '10 AM', '9 to 4', 'maybe afternoon', 'after 2 PM', 'I am busy in the morning', 'next Saturday morning', 'the 2nd',
    'yes', 'evening', 'option 2 in the morning', 'I have 2 questions', 'Saturday or Sunday morning', 'every morning', 'Saturday January 9 morning']) {
    assert.equal(answer(text, 'choose'), 'clarify_choice', text);
  }
  assert.equal(answer('Sunday morning', 'choose'), 'day_unavailable');
  assert.deepEqual(say(offered(), 'Saturday').desk.says, ['clarify_choice', ...OFFERS]);
});

test('no mix of phrases makes the desk pick something that was not said', () => {
  const days = ['', 'Saturday', 'Sunday', 'January 2', 'January 3', 'next Saturday', 'Wednesday', 'the 9th'];
  const times = ['', 'morning', 'afternoon', '9 AM', '2 PM', '9 PM', '3 PM', 'option one', 'option two', 'option three', '9 to 11', '2 to 4'];
  const against = /\b(not|no|never|except|maybe|Sunday|Wednesday|January 3|next|9th|9 PM|3 PM|three)\b|can't/;
  let selected = 0;
  for (const start of ['', 'not ', "I can't do ", 'maybe ', 'no ', 'never ', 'except ']) {
    for (const day of days) for (const time of times) for (const link of [' ', ' or ', ', not ', ' and ', ' instead of ', ' but not ']) {
      for (const end of ['', 'Saturday', 'Sunday', 'morning', 'afternoon']) {
        const text = `${start}${day} ${time}${end && link}${end}`;
        const reply = desk.understand(text, 'choose');
        if (reply.kind !== 'slot') continue;
        selected += 1;
        const named = [/morning|9 AM|option one|9 to 11/.test(text), /afternoon|2 PM|option two|2 to 4/.test(text)];
        assert.deepEqual(named, [reply.slot === 1, reply.slot === 2], text);
        assert.doesNotMatch(text, against);
      }
    }
    for (const day of days) for (const link of [' or ', ', not ', ' instead of ', ' but not ']) for (const end of days) {
      const text = `${start}change my delivery to ${day}${end && link}${end}`;
      if (desk.understand(text, 'request').kind !== 'offer') continue;
      assert.match(text, /Saturday|January 2/);
      assert.doesNotMatch(text, against);
    }
  }
  assert.ok(selected > 50);
});

test('an approved yes points at the Confirm button and books nothing', () => {
  for (const text of ['Yes', "That's right.", 'yes, confirm', 'OK thank you']) assert.equal(answer(text, 'review'), 'confirmation', text);
  const s = say(chosen(), 'Yes');
  assert.deepEqual([s.desk.stage, s.desk.selected, s.receipt, s.booking], ['review', 2, null, desk.BOOKING]);
  for (const text of ['No', 'not that one', 'wrong', 'banana']) {
    const back = say(chosen(), text);
    assert.deepEqual([back.desk.stage, back.desk.selected, back.desk.says[0]], ['choose', null, 'clarify_choice'], text);
  }
  assert.equal(say(chosen(), 'Saturday morning').desk.selected, 1);
});

// ---- the review card

test('only approved text reaches the desk', () => {
  let s = f.recognized(f.begin(f.initialState()), 'Change my delivery to Saturday');
  assert.deepEqual([s.desk.received, s.desk.says, s.desk.stage], [[], ['greeting'], 'request']);
  assert.equal(f.confirm(s), s);
  s = f.edit(s, 'Change my delivery to Sunday');
  assert.deepEqual(s.desk.received, []);
  assert.deepEqual(f.cancel(s).desk, f.initialState().desk);
  assert.deepEqual(f.approve(s).desk.received, ['Change my delivery to Sunday']);
});

test('a wrong day can be corrected before it is sent', () => {
  let s = f.recognized(f.begin(f.initialState()), 'I want to change my delivery to Sunday.');
  s = f.approve(f.edit(s, 'I want to change my delivery to Saturday.'));
  assert.deepEqual([s.desk.received, s.desk.says], [['I want to change my delivery to Saturday.'], OFFERS]);
  assert.equal(s.card.raw, 'I want to change my delivery to Sunday.');
});

test('blank text cannot be approved, and an empty result asks to try again', () => {
  const s = f.edit(f.type(f.initialState()), '   ');
  assert.equal(f.approve(s), s);
  const empty = f.recognized(f.begin(f.initialState()), ' ');
  assert.deepEqual([empty.card, empty.desk.says, empty.desk.received], [null, ['retry'], []]);
  assert.deepEqual(f.recognized(f.begin(f.next(offered())), '').desk.says, ['retry', ...OFFERS]);
});

test('editing, signing again, typing or canceling after approval takes the answer back', () => {
  for (const [name, change] of [['edit', (s) => f.edit(s, 'Saturday morning')], ['resign', f.resign], ['cancel', f.cancel],
    ['begin', f.begin], ['type', f.type]]) {
    const s = change(chosen());
    assert.deepEqual([s.desk, s.booking, s.receipt], [offered().desk, desk.BOOKING, null], name);
    assert.equal(!!s.card && s.card.approved, false, name);
    assert.equal(f.confirm(s), s, name);
  }
  assert.equal(f.resign(chosen()).card, null);
  assert.equal(f.type(chosen()).card.text, '');
  assert.equal(f.edit(chosen(), 'Saturday afternoon').card.approved, true); // the same words are no edit
});

test('nothing can be selected or confirmed while an answer is open', () => {
  for (const open of [f.begin, f.type, (s) => f.recognized(f.begin(s), 'Saturday morning')].map((action) => (s) => action(f.next(s)))) {
    const s = open(chosen());
    assert.equal(f.canConfirm(s), false);
    assert.equal(f.confirm(s), s);
    assert.equal(f.select(s, 1), s);
  }
});

test('signing or typing after approval takes back the reply, the received answer and the selected time', () => {
  for (const action of [f.begin, f.type]) {
    assert.deepEqual(action(offered()).desk, f.initialState().desk);
    assert.deepEqual(action(f.select(offered(), 2)).desk, f.initialState().desk);
    assert.deepEqual(action(chosen()).desk, offered().desk);
  }
});

test('a time cannot be confirmed after a new answer failed', () => {
  for (const [name, start] of [['approved', chosen()], ['button', f.select(offered(), 2)], ['next answer', f.next(chosen())],
    ['next answer after the button', f.select(f.next(offered()), 2)], ['approved yes', say(chosen(), 'Yes')]]) {
    for (const failed of [f.stopped(f.begin(start)), f.stopped(f.begin(f.resign(start))), f.resign(start)]) {
      assert.deepEqual([f.canConfirm(failed), failed.desk.selected, failed.receipt], [false, null, null], name);
      assert.equal(f.confirm(failed), failed, name);
    }
  }
  assert.equal(f.canConfirm(f.stopped(chosen())), true); // nobody was signing
});

test('the next answer keeps what the desk already has', () => {
  const s = f.next(offered());
  assert.deepEqual([s.card, s.desk], [null, offered().desk]);
  assert.equal(say(offered(), 'Saturday afternoon').desk.selected, 2);
  assert.deepEqual(f.cancel(f.type(f.next(offered()))).desk, offered().desk);
  const open = f.recognized(f.begin(f.initialState()), 'x');
  assert.equal(f.next(open), open); // an answer that is not approved cannot be skipped
});

test('text that nobody asked for is ignored', () => {
  const s = f.initialState();
  assert.equal(f.recognized(s, 'Change my delivery to Saturday'), s);
  assert.equal(f.edit(s, 'x'), s);
  assert.equal(f.approve(s), s);
  assert.equal(f.select(s, 1), s);
});

// ---- booking

test('the receipt matches the slot, and the booking changes only then', () => {
  for (const [slot, text, when] of [[1, 'Saturday morning', ONE], [2, 'option two', TWO]]) {
    for (const s of [chosen(text), f.select(offered(), slot)]) {
      assert.equal(desk.when(s.booking), OLD);
      const done = f.confirm(s);
      assert.equal(desk.when(done.booking), when);
      assert.deepEqual([desk.when(done.receipt.from), desk.when(done.receipt.to), done.receipt.order], [OLD, when, 'Order 4821']);
      assert.deepEqual(done.desk.says, [`confirm_${slot}`, 'goodbye']);
    }
  }
});

test('confirming twice books once, and nothing changes afterwards', () => {
  const done = f.confirm(chosen());
  for (const again of [f.confirm, f.begin, f.type, f.resign, f.cancel, f.approve, (s) => f.select(s, 1), (s) => f.edit(s, 'x'),
    (s) => f.recognized(s, 'Saturday morning'), f.next]) assert.equal(again(done), done);
});

test('starting over brings back the first state', () => {
  assert.deepEqual(f.initialState().booking, desk.BOOKING);
  assert.deepEqual(f.initialState(), { ...f.initialState(), card: null, receipt: null, signing: false });
});

// ---- the clips

test('there are twelve replies, whole sentences, the same in the manifest and at the desk', () => {
  assert.deepEqual(Object.keys(CLIPS).sort(), ['clarify_choice', 'clarify_day', 'clarify_intent', 'confirm_1', 'confirm_2', 'day_unavailable', 'goodbye',
    'greeting', 'offer_1', 'offer_2', 'out_of_scope', 'retry']);
  assert.deepEqual(Object.keys(desk.SENTENCES).sort(), Object.keys(CLIPS).sort());
  for (const [key, clip] of Object.entries(CLIPS)) {
    assert.equal(clip.text, desk.SENTENCES[key]);
    assert.match(clip.text, /^[A-Z].*[.]$/);
    assert.deepEqual(clip, { text: clip.text, file: `/assist/clips/${key}.mp4`, status: 'pending_review', reviewer: null, reviewed_at: null, sha256: null });
    assert.equal(whyNoClip(key, desk.SENTENCES[key], CLIPS), 'pending_review');
  }
  for (const n of [1, 2]) {
    for (const key of [`offer_${n}`, `confirm_${n}`]) {
      assert.match(CLIPS[key].text, n === 1 ? /Saturday, January 2, 2027, between 9:00 and 11:00 in the morning, Eastern Time/
        : /Saturday, January 2, 2027, between 2:00 and 4:00 in the afternoon, Eastern Time/, key);
    }
  }
});

test('the preview sentence is not a reply of the desk and is never called reviewed', () => {
  assert.deepEqual(PREVIEW, { text: 'We have two delivery times on Saturday. Which one works for you?', file: '/assist/clips/offer_asl.mp4',
    status: 'pending_review', reviewer: null, reviewed_at: null, sha256: null });
  assert.equal(PREVIEW_LABEL, 'PRIVATE PREVIEW — ASL not reviewed by a fluent signer');
  assert.ok(!('offer_asl' in CLIPS) && !('offer_asl' in desk.SENTENCES));
  assert.equal(whyNoClip('offer_asl', PREVIEW.text, { offer_asl: PREVIEW }), 'pending_review');
  assert.deepEqual(desk.SLOTS.map((s) => s.weekday), ['Saturday', 'Saturday']); // what the sentence says
});

test('a clip plays only when it was reviewed and says exactly this', () => {
  const good = { ...CLIPS.greeting, status: 'reviewed', reviewer: 'R', reviewed_at: '2026-12-30', sha256: 'a'.repeat(64) };
  const why = (changes, key = 'greeting') => whyNoClip(key, desk.SENTENCES[key], { [key]: { ...good, ...changes } });
  assert.equal(why({}), null);
  assert.equal(why({ text: 'Hello.' }), 'mismatch');
  assert.equal(why({ file: '/assist/clips/goodbye.mp4' }), 'mismatch');
  assert.equal(why({}, 'goodbye'), 'mismatch');
  assert.equal(why({ sha256: null }), 'pending_review');
  assert.equal(why({ reviewer: '' }), 'pending_review');
  assert.equal(why({ reviewed_at: null }), 'pending_review');
  assert.equal(why({ status: 'Reviewed' }), 'pending_review');
  assert.equal(whyNoClip('greeting', desk.SENTENCES.greeting, {}), 'missing');
});

// ---- the replay

test('the replay corrects a wrong day and books the slot it selected', () => {
  let s = f.initialState();
  const seen = STEPS.map((step) => { s = step.run(s); assert.match(step.caption, /^[A-Z].*\.$/); return s; });
  assert.ok(seen.some((x) => x.card && /Sunday/.test(x.card.text) && !x.desk.received.length));
  assert.equal(seen.flatMap((x) => x.desk.received).some((text) => /Sunday/.test(text)), false);
  assert.ok(seen.some((x) => x.desk.says.join() === OFFERS.join()));
  const booked = seen.filter((x) => x.receipt);
  assert.deepEqual([booked.length, desk.when(booked[0].receipt.to), desk.when(booked[0].booking)], [1, TWO, TWO]);
  assert.deepEqual(s, f.initialState());
});
