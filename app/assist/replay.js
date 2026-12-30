// A written demonstration of correcting a wrong day. It uses the same rules as a
// real conversation, but no camera and no recognition, and every text is fixed.

import * as flow from './flow.js';

const WRONG = 'I want to change my delivery to Sunday.';
const RIGHT = 'I want to change my delivery to Saturday.';

export const STEPS = [
  { caption: 'The customer signs that they want Saturday.', run: (s) => flow.begin(s) },
  { caption: 'The text on the card is wrong on purpose. It says Sunday.', run: (s) => flow.recognized(s, WRONG) },
  { caption: 'The customer corrects Sunday to Saturday. The desk has seen nothing yet.', run: (s) => flow.edit(s, RIGHT) },
  { caption: 'The customer approves. Only now does the desk get the text, and it offers two times.', run: flow.approve },
  { caption: 'The customer signs an answer and checks its text.', run: (s) => flow.recognized(flow.begin(flow.next(s)), 'Saturday afternoon, please.') },
  { caption: 'The customer approves it. The desk shows the exact time, and the booking has not changed.', run: flow.approve },
  { caption: 'The customer confirms. The receipt shows the same time.', run: flow.confirm },
  { caption: 'Start over brings back the first booking.', run: flow.initialState },
];
