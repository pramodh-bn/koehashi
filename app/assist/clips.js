// The ASL clip for each sentence of the desk: one whole sentence, one clip.
//
// A clip stays off until a fluent signer has checked that it says exactly this
// sentence. Then set status to 'reviewed', and fill in reviewer, reviewed_at and
// the sha256 of the file. If anything does not match, the page shows only the text.

const clip = (key, text) => [key, {
  text, file: `/assist/clips/${key}.mp4`, status: 'pending_review', reviewer: null, reviewed_at: null, sha256: null,
}];

export const CLIPS = Object.fromEntries([
  clip('greeting', 'Hello. This is the delivery support desk. I can help you change your delivery time.'),
  clip('clarify_intent', 'I did not understand that. Please sign again, or type what you need.'),
  clip('clarify_day', 'I am not sure which day you want. Please sign the day again, or type it.'),
  clip('day_unavailable', 'That day is not available. I can only offer two times on Saturday, January 2, 2027.'),
  clip('out_of_scope', 'I can only change the delivery time here. I cannot help with anything else.'),
  clip('offer_1', 'Option one is Saturday, January 2, 2027, between 9:00 and 11:00 in the morning, Eastern Time.'),
  clip('offer_2', 'Option two is Saturday, January 2, 2027, between 2:00 and 4:00 in the afternoon, Eastern Time.'),
  clip('clarify_choice', 'I am not sure which time you want. Please choose option one or option two.'),
  clip('confirm_1', 'Thank you. Your demo delivery is now set for Saturday, January 2, 2027, between 9:00 and 11:00 in the morning, Eastern Time.'),
  clip('confirm_2', 'Thank you. Your demo delivery is now set for Saturday, January 2, 2027, between 2:00 and 4:00 in the afternoon, Eastern Time.'),
  clip('goodbye', 'Thank you for using the delivery support desk. Goodbye.'),
  clip('retry', 'I did not catch that. Please try again, or type it.'),
]);

// One more sentence, for a private preview only (--clip-preview, never on a public
// server). It asks what offer_1 and offer_2 say with the exact times. It is not one
// of the desk's replies, and nobody fluent has checked its clip.
export const [, PREVIEW] = clip('offer_asl', 'We have two delivery times on Saturday. Which one works for you?');
export const PREVIEW_LABEL = 'PRIVATE PREVIEW — ASL not reviewed by a fluent signer';

// null if the clip of this sentence may play, else why not.
export function whyNoClip(key, text, clips) {
  const found = Object.hasOwn(clips, key) ? clips[key] : null;
  if (!found) return 'missing';
  if (found.text !== text || found.file !== `/assist/clips/${key}.mp4`) return 'mismatch';
  const reviewed = found.status === 'reviewed' && found.reviewer && found.reviewed_at && /^[0-9a-f]{64}$/.test(found.sha256 || '');
  return reviewed ? null : 'pending_review';
}

// The bytes of the clip if they are the reviewed ones. Throws 'missing', 'mismatch' or 'load_error'.
export async function loadClip({ file, sha256 }) {
  let answer;
  let bytes;
  try {
    answer = await fetch(file);
    bytes = await answer.arrayBuffer();
  } catch {
    throw new Error('load_error');
  }
  if (!answer.ok) throw new Error(answer.status === 404 ? 'missing' : 'load_error');
  if (!window.crypto.subtle) throw new Error('load_error'); // only on localhost and HTTPS
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  if ([...digest].map((b) => b.toString(16).padStart(2, '0')).join('') !== sha256) throw new Error('mismatch');
  return new Blob([bytes], { type: 'video/mp4' });
}
