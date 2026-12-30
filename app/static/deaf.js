import { track } from '/events.js';
import { $, createPage, setText } from '/page.js';

let shown = null; // the turn whose signing video is loaded
let reviewing = null; // the turn whose text is in the review box
let recognized = ''; // what the box held at first
let edited = null; // the last turn whose text was changed

function play(speed) {
  const video = $('avatar');
  video.currentTime = 0;
  video.playbackRate = speed;
  video.play().catch(() => setText('play-state', 'Press play to see the signing.'));
}

function showAvatar(state) {
  const turn = state.turns.filter((t) => t.side === 'speaker' && t.text).at(-1);
  setText('incoming', turn ? turn.text : 'Nothing yet.');
  const ready = !!turn && turn.avatar;
  $('avatar').hidden = !ready;
  $('avatar-controls').hidden = !ready;
  if (!turn) return;
  if (!ready) {
    const waiting = state.turn === turn.turn;
    setText('play-state', waiting ? 'The signing video is being made.' : 'There is no signing video for this text. Please read it.');
    return;
  }
  if (turn.turn === shown) return;
  shown = turn.turn;
  setText('play-state', page.config.mode === 'mock' ? 'MOCK avatar: a moving test picture, not signing.' : 'Signed by Sign-Speak’s AI avatar.');
  $('avatar').src = `/media/${turn.turn}/avatar.mp4`;
  play(1);
}

function showReview(state, busy) {
  const turn = state.phase === 'review' ? state.turns.find((t) => t.turn === state.turn) : null;
  $('review').hidden = !turn;
  if (!turn) { reviewing = null; return; }
  if (reviewing !== turn.turn) {
    reviewing = turn.turn;
    setText('review-raw', turn.recognized.trim() ? turn.recognized : '(IRIS 5 returned no text. You can type what you signed, or discard and sign again.)');
    setText('review-meta', turn.relative_score === null ? ''
      : `Relative score: ${turn.relative_score.toFixed(2)}. It only helps compare results; it does not tell you whether the text is right.`);
    recognized = turn.recognized.trim();
    $('review-draft').value = recognized;
  }
  $('btn-approve').disabled = busy || !$('review-draft').value.trim();
  $('btn-discard').disabled = busy;
}

const page = createPage({
  side: 'deaf',
  kind: 'video',
  device: 'camera',
  mock: 'Mock mode: your recording goes only to the computer that runs this app. Your signing is not read, and the video is dropped right away.',
  live: 'What you record goes to Sign-Speak, a company outside this app, to be turned into English. Its terms let it keep '
    + 'content and use it to train its AI models. Only continue if you agree and everyone in view agrees.',
  onState(state, { capture, busy }) {
    if ($('self-view').srcObject !== capture.stream) $('self-view').srcObject = capture.stream;
    $('self-view').hidden = !capture.on;
    showAvatar(state);
    showReview(state, busy);
  },
});

$('btn-again').addEventListener('click', () => play(1));
$('btn-slow').addEventListener('click', () => play(0.5));
$('avatar').addEventListener('play', () => track('avatar.play'));
$('review-draft').addEventListener('input', () => {
  if (edited !== reviewing) track('review.edit');
  edited = reviewing;
  page.render();
});
$('btn-approve').addEventListener('click', () => {
  const turn = reviewing;
  track('approve.click', { edited: $('review-draft').value.trim() !== recognized });
  page.act(() => page.send(`/turns/${turn}/approve`, { text: $('review-draft').value }));
});
$('btn-discard').addEventListener('click', () => {
  const turn = reviewing;
  track('discard.click');
  page.act(() => page.send(`/turns/${turn}/cancel`));
});
page.run();
