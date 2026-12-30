// One conversation with the desk, with no DOM and no network.
//
// Rules it enforces:
// - Only text that the customer approved reaches the desk.
// - Changing an approved answer takes it back, with everything that followed from it.
// - Only confirm() changes the booking, once, and only for a selected slot.

import { BOOKING, ORDER, SLOTS, understand } from './desk.js';

const OFFERS = ['offer_1', 'offer_2'];

export function initialState() {
  return {
    desk: { stage: 'request', says: ['greeting'], selected: null, received: [] }, // stage: request, choose, review, done
    before: null, // the desk as it was before it got the approved answer on the card
    card: null, // { text, raw: what recognition returned or null, approved }
    signing: false,
    booking: BOOKING,
    receipt: null, // { order, from, to }
  };
}

const over = (state) => state.desk.stage === 'done';
export const isOpen = (state) => state.signing || (!!state.card && !state.card.approved);
export const canApprove = (state) => !!state.card && !state.card.approved && state.card.text.trim() !== '';
export const canSelect = (state) => !isOpen(state) && ['choose', 'review'].includes(state.desk.stage);
export const canConfirm = (state) => !isOpen(state) && state.desk.stage === 'review';

const takeBack = (state) => (state.card && state.card.approved ? { ...state, desk: state.before, before: null } : state);

const unselect = (state) => (state.desk.stage === 'review'
  ? { ...state, desk: { ...state.desk, stage: 'choose', says: OFFERS, selected: null } } : state);

// Leaves the approved answer with the desk and makes room for the next one.
export const next = (state) => (!over(state) && state.card && state.card.approved ? { ...state, card: null, before: null } : state);

// Signing or typing. While an approved answer is on the card, this replaces it.
export const begin = (state) => (over(state) ? state : { ...takeBack(state), card: null, signing: true });
export const type = (state) => (over(state) ? state
  : { ...takeBack(state), signing: false, card: { text: '', raw: null, approved: false } });

// Signing ended without a result, for example because the connection was lost.
// The customer wanted to say something else, so an earlier selection no longer counts.
export const stopped = (state) => (state.signing ? { ...unselect(state), signing: false } : state);

export function recognized(state, text) {
  if (over(state) || !state.signing) return state;
  if (text.trim()) return { ...state, signing: false, card: { text, raw: text, approved: false } };
  const { desk } = state;
  const says = desk.stage === 'request' ? ['retry'] : ['retry', ...OFFERS];
  return { ...state, signing: false, desk: { ...desk, stage: desk.stage === 'request' ? 'request' : 'choose', selected: null, says } };
}

// The answer on the card.
export function edit(state, text) {
  if (over(state) || !state.card || state.card.text === text) return state;
  return { ...takeBack(state), card: { ...state.card, text, approved: false } };
}
export const cancel = (state) => (over(state) ? state : { ...takeBack(state), card: null, signing: false });
export const resign = (state) => (over(state) ? state : unselect(cancel(state)));

function answered(desk, reply) {
  switch (reply.kind) {
    case 'offer': return { stage: 'choose', says: OFFERS, selected: null };
    case 'slot': return { stage: 'review', says: OFFERS, selected: reply.slot };
    case 'confirmation': return {};
    default: {
      const offers = desk.stage !== 'request' || reply.key === 'day_unavailable';
      return { stage: offers ? 'choose' : 'request', says: offers ? [reply.key, ...OFFERS] : [reply.key], selected: null };
    }
  }
}

export function approve(state) {
  if (over(state) || !canApprove(state)) return state;
  const text = state.card.text.trim();
  const { desk } = state;
  const next = answered(desk, understand(text, desk.stage));
  return { ...state, before: desk, card: { ...state.card, approved: true }, desk: { ...desk, ...next, received: [...desk.received, text] } };
}

export const select = (state, id) => (canSelect(state) && SLOTS.some((s) => s.id === id)
  ? { ...state, desk: { ...state.desk, stage: 'review', says: OFFERS, selected: id } } : state);

export function confirm(state) {
  if (!canConfirm(state)) return state;
  const to = SLOTS.find((s) => s.id === state.desk.selected);
  return {
    ...state,
    booking: to,
    receipt: { order: ORDER, from: state.booking, to },
    desk: { ...state.desk, stage: 'done', says: [`confirm_${to.id}`, 'goodbye'] },
    card: null,
    before: null,
  };
}
