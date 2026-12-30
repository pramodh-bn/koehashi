import { $, createPage, setText } from '/page.js';

let shown = null; // the turn whose voice is loaded
let loaded = false;

const page = createPage({
  side: 'speaker',
  kind: 'audio',
  device: 'microphone',
  mock: 'Mock mode: your recording goes only to the computer that runs this app. It is not understood, and is dropped right away.',
  live: 'What you record goes to Sign-Speak, a company outside this app, to be turned into text. Its terms let it keep '
    + 'content and use it to train its AI models. Only continue if you agree.',
  onState(state) {
    const first = !loaded; // after a reload, do not talk by surprise
    loaded = true;
    const turn = state.turns.filter((t) => t.side === 'deaf' && t.text).at(-1);
    setText('incoming', turn ? turn.text : 'Nothing yet.');
    if (!turn || !turn.voice) {
      if (turn && turn.turn !== shown) { $('voice').hidden = true; setText('play-state', ''); }
      return;
    }
    if (turn.turn === shown) return;
    shown = turn.turn;
    $('voice').hidden = false;
    $('voice').src = `/media/${turn.turn}/speech.mp3`;
    const note = page.config.mode === 'mock' ? ' (Mock voice: silence.)' : '';
    if (first) { setText('play-state', `Press play to hear it.${note}`); return; }
    $('voice').play().then(() => setText('play-state', `Speaking the approved text.${note}`),
      () => setText('play-state', `Press play to hear it.${note}`));
  },
});

$('voice').addEventListener('ended', () => setText('play-state', 'Finished. Press play to hear it again.'));
page.run();
