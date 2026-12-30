// The simulated delivery desk: what it knows, what it says, and how it reads an
// approved answer. Fixed rules, no DOM and no network.
//
// It never guesses. An answer counts only when it names exactly one thing that
// the desk knows and every other word is harmless. Otherwise the desk asks again.

export const ORDER = 'Order 4821';
const slot = (id, weekday, date, time) => ({ id, weekday, date, time, zone: 'Eastern Time (ET)' });
export const BOOKING = slot(0, 'Wednesday', 'December 30, 2026', '9:00–11:00 AM');
export const SLOTS = [
  slot(1, 'Saturday', 'January 2, 2027', '9:00–11:00 AM'),
  slot(2, 'Saturday', 'January 2, 2027', '2:00–4:00 PM'),
];
export const when = (s) => `${s.weekday}, ${s.date}, ${s.time} ${s.zone}`;

// Everything the desk can say. clips.js has the same sentences with their ASL clips.
export const SENTENCES = {
  greeting: 'Hello. This is the delivery support desk. I can help you change your delivery time.',
  clarify_intent: 'I did not understand that. Please sign again, or type what you need.',
  clarify_day: 'I am not sure which day you want. Please sign the day again, or type it.',
  day_unavailable: 'That day is not available. I can only offer two times on Saturday, January 2, 2027.',
  out_of_scope: 'I can only change the delivery time here. I cannot help with anything else.',
  offer_1: 'Option one is Saturday, January 2, 2027, between 9:00 and 11:00 in the morning, Eastern Time.',
  offer_2: 'Option two is Saturday, January 2, 2027, between 2:00 and 4:00 in the afternoon, Eastern Time.',
  clarify_choice: 'I am not sure which time you want. Please choose option one or option two.',
  confirm_1: 'Thank you. Your demo delivery is now set for Saturday, January 2, 2027, between 9:00 and 11:00 in the morning, Eastern Time.',
  confirm_2: 'Thank you. Your demo delivery is now set for Saturday, January 2, 2027, between 2:00 and 4:00 in the afternoon, Eastern Time.',
  goodbye: 'Thank you for using the delivery support desk. Goodbye.',
  retry: 'I did not catch that. Please try again, or type it.',
};

// ---- reading

const words = (text) => new Set(text.split(' '));
const NUMBERS = { two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12 };
const MONTH = '(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec)';
const HARMLESS = words('i we you it my our a an the this that is are be on at in for to of and or between from please thanks thank hello hi yes yeah ok okay sure '
  + 'want need would like prefer choose pick take select get have can could will me us do works work good great fine best one time slot option day '
  + 'eastern et delivery deliver delivered package parcel order instead');
const YES = words('yes yeah correct right confirm confirmed ok okay sure good perfect');
const YES_TOO = words('that is it thank thanks you please i the a looks this');
const UNSURE = /\b(maybe|perhaps|might|possibly|if|unless|either|any|before|after|until|by|since|next|last|following|every|each|except|week|weeks|weekend|month|later|earlier|soon)\b/;
const NOT = /\b(not|no|never|none|neither|nor|without|cannot|unable)\b/;
const NT = /\b(do|does|did|ca|wo|is|are|was|would|could|should|ai|have|has)n'?t\b/g;
const CHANGE = /\b(change|move|switch|postpone|delay)\b.*\b(delivery|package|parcel|order|time|day|date|slot|it)\b|\b(reschedule|rebook)\b|\b(different|another|new|other) (delivery )?(day|time|date|slot)\b/;
const ELSE = /\b(address|street|refund|return|cancel|money|pay|payment|price|cost|charge|damaged|broken|lost|missing|stolen|driver|track|tracking|where|status|complain|complaint|phone|email|account|password|manager)\b/;

// Lower case, one spelling for each thing, and marks for what the desk knows:
// <sat> <other> a day, <1> <2> a slot, <wrong> another time or option, <old> the
// present booking, <stranger> another order.
function read(text) {
  let s = ` ${text.toLowerCase().replace(/[’‘]/g, "'").replace(/^\s*\[mock\]/, ' ')} `;
  s = s.replace(NT, ' not ').replace(/\b([ap])\.\s?m\b\.?/g, '$1m').replace(/\s*[–—]\s*/g, ' - ').replace(/(\d)-(\d)/g, '$1 - $2');
  s = s.replace(/\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b/g, (n) => NUMBERS[n]);
  s = s.replace(/(\d) ?o'?clock\b/g, '$1:00');
  s = s.replace(/\border( number)?( is)? ?#?(\d{3,})/g, (all, a, b, number) => (number === '4821' ? 'order' : ' <stranger> '));
  // dates
  const day = (d, year) => (Number(d) === 2 && (!year || Number(year) % 100 === 27) ? ' <sat> ' : ' <other> ');
  const date = (m, d, year) => (/^jan/.test(m) ? day(d, year) : /^dec/.test(m) && Number(d) === 30 ? ' <today> ' : ' <other> ');
  s = s.replace(new RegExp(`\\b${MONTH}\\.? (?:the )?(\\d{1,2})(?:st|nd|rd|th)?\\b(?:,? (20\\d\\d))?`, 'g'), (all, m, d, y) => date(m, d, y));
  s = s.replace(new RegExp(`\\b(\\d{1,2})(?:st|nd|rd|th)? (?:of )?${MONTH}\\b(?:,? (20\\d\\d))?`, 'g'), (all, d, m, y) => date(m, d, y));
  s = s.replace(/\b(\d{1,2})\/(\d{1,2})(?:\/((?:20)?\d\d))?\b/g, (all, m, d, y) => (Number(m) === 1 ? day(d, y) : ' <other> '));
  s = s.replace(/\bsaturday( the 2nd)?\b/g, ' <sat> ').replace(/\b(monday|tuesday|thursday|friday|sunday|tomorrow)\b/g, ' <other> ')
    .replace(/\b(wednesday|today)('s)?\b/g, ' <today> ')
    .replace(/\b(from|my|the) +<today>( +<today>)*(?= +(to|delivery|package|parcel|order)\b)/g, ' <old> ').replace(/<today>/g, ' <other> ');
  // slots
  const first = { 1: ' <1> ', one: ' <1> ', 2: ' <2> ' };
  s = s.replace(/\b(?:option|slot|choice|number) (?:number )?(one|\d+)\b/g, (all, n) => first[n] || ' <wrong> ');
  s = s.replace(/\b(first|1st|second|2nd) (?:one|option|slot|choice|time)\b/g, (all, n) => (/^(f|1)/.test(n) ? ' <1> ' : ' <2> '));
  s = s.replace(/\b(\d{1,2})(?::00)? ?(am|pm)? ?(?:-|to|and|until) ?(\d{1,2})(?::00)? ?(am|pm)?\b/g, (all, a, half1, b, half2) => {
    const range = `${a}-${b}`;
    if (range === '9-11' && half1 !== 'pm' && half2 !== 'pm') return ' <1> ';
    return range === '2-4' && half1 !== 'am' && half2 !== 'am' ? ' <2> ' : ' <wrong> ';
  });
  s = s.replace(/\b(\d{1,2})(:\d\d)? ?(am|pm)\b|\b(\d{1,2})(:\d\d)\b|\bat (\d{1,2})\b(?!:)/g, (all, a, m1, half, b, m2, c) => {
    const hour = Number(a || b || c);
    if ((m1 || m2 || ':00') !== ':00') return ' <wrong> ';
    if (hour === 9 && half !== 'pm') return ' <1> ';
    return hour === 2 && half !== 'am' ? ' <2> ' : ' <wrong> ';
  });
  s = s.replace(/\bmorning\b/g, ' <1> ').replace(/\bafternoon\b/g, ' <2> ');
  s = s.replace(/^[\s.!]*(one|1|2)[\s.!]*$/, (all, n) => first[n]);
  return s;
}

const has = (s, mark) => s.includes(`<${mark}>`);
const wordsOf = (s) => s.replace(/<\w+>/g, ' ').split(/[^\w']+/).filter(Boolean);
const harmless = (s) => wordsOf(s).every((word) => HARMLESS.has(word));
const clauses = (s) => s.split(/[.;!?]|\bso\b|\bplease\b|\bbut\b/);

// 'sat', 'other', 'unclear' or null for no day at all.
function dayIn(s) {
  const named = ['sat', 'other'].filter((mark) => has(s, mark));
  const inClause = clauses(s).some((c) => NOT.test(c) && (has(c, 'sat') || has(c, 'other')));
  if (/\d(st|nd|rd|th)\b/.test(s)) return 'unclear'; // a day of which month?
  if (!named.length) return null;
  const others = s.match(/<other>/g) || [];
  return named.length > 1 || inClause || UNSURE.test(s) || others.length > 1 ? 'unclear' : named[0];
}

function readRequest(s) {
  const change = clauses(s).some((c) => CHANGE.test(c) && !(NOT.test(c) && !has(c, 'sat') && !has(c, 'other'))) || (CHANGE.test(s) && !NOT.test(s));
  const day = dayIn(s);
  if (has(s, 'stranger') || (!change && !(day && harmless(s)))) return { kind: 'clarify', key: 'clarify_intent' };
  if (day === 'sat') return { kind: 'offer' };
  return { kind: 'clarify', key: day === 'other' ? 'day_unavailable' : 'clarify_day' };
}

// Words such as "not" and "maybe" are not harmless, so an answer with them is never clear.
function readChoice(s) {
  const slots = SLOTS.filter(({ id }) => has(s, id));
  const clear = !has(s, 'wrong') && !has(s, 'stranger') && harmless(s);
  if (clear && dayIn(s) === 'other') return { kind: 'clarify', key: 'day_unavailable' };
  if (clear && !has(s, 'other') && !has(s, 'old') && slots.length === 1) return { kind: 'slot', slot: slots[0].id };
  return { kind: 'clarify', key: 'clarify_choice' };
}

function isYes(s) {
  const all = wordsOf(s.replace(/'s\b/g, ' is'));
  return !s.includes('<') && all.some((word) => YES.has(word)) && all.every((word) => YES.has(word) || YES_TOO.has(word));
}

// stage: 'request', 'choose' (two slots were offered) or 'review' (one is selected).
// Returns { kind: 'offer' | 'slot' | 'confirmation' | 'clarify', slot?, key? }.
export function understand(text, stage) {
  const s = read(text);
  if (ELSE.test(s)) return { kind: 'clarify', key: 'out_of_scope' };
  if (stage === 'request') return readRequest(s);
  if (stage === 'review' && isYes(s)) return { kind: 'confirmation' };
  return readChoice(s);
}
