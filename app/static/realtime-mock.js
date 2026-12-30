// Offline stand-in for Sign-Speak. Loaded only in mock mode.
//
// A second RTCPeerConnection in this page answers the call, so the real offer,
// media order, data channel and hang-up code all run without any network
// service. It does not look at the video: its text is fixed and marked [MOCK].
// Its avatar is a test picture marked MOCK that does not sign anything.

const LINES = [
  '[MOCK] Hello, this is sample text, not recognition.',
  '[MOCK] A second sample sentence for testing.',
];

function testPicture() {
  const canvas = Object.assign(document.createElement('canvas'), { width: 480, height: 360 });
  const draw = canvas.getContext('2d');
  const picture = { active: false, stream: canvas.captureStream(15) };
  let step = 0;
  const timer = setInterval(() => {
    step += picture.active ? 12 : 1;
    draw.fillStyle = '#26323d';
    draw.fillRect(0, 0, 480, 360);
    draw.fillStyle = picture.active ? '#f2b632' : '#7d8b99';
    draw.fillRect(step % 440, 250, 40, 40);
    draw.fillStyle = '#ffffff';
    draw.font = 'bold 40px sans-serif';
    draw.fillText('MOCK AVATAR', 90, 120);
    draw.font = '24px sans-serif';
    draw.fillText(picture.active ? 'pretending to sign' : 'waiting', 150, 170);
  }, 66);
  picture.stop = () => { clearInterval(timer); picture.stream.getTracks().forEach((t) => t.stop()); };
  return picture;
}

// line(n): the made-up text of the n-th recording.
export function createMockSignSpeak({ avatar = true, line: lineOf = (n) => LINES[n % LINES.length] } = {}) {
  const mock = {
    auto: true, // tests set this to false and send their own events
    offers: [], // SDP offers received
    requests: [], // { method, url, authorization }
    received: [], // events the page sent
    // Events after a hang-up have nowhere to go.
    emit(event) { if (channel) channel.send(JSON.stringify({ event_id: crypto.randomUUID(), client_event_id: null, ...event })); },
    channelState: () => (channel ? channel.readyState : 'none'),
  };
  let pc = null;
  let channel = null;
  let count = 0;
  let usage = 0;
  let picture = null;
  let queue = []; // sentences the avatar has not finished
  let signing = null; // { item, timer }

  function signNext() {
    signing = null;
    if (picture) picture.active = false;
    if (!queue.length) return;
    const { text, request } = queue.shift();
    const item = `item_avatar_${crypto.randomUUID().slice(0, 8)}`;
    if (picture) picture.active = true;
    mock.emit({ type: 'slg.render.started', client_event_id: request, item_id: item, text });
    signing = {
      item,
      timer: setTimeout(() => {
        mock.emit({ type: 'slg.render.done', item_id: item, status: 'completed' });
        usage += 1.5;
        mock.emit({ type: 'usage.update', usage: { input_seconds: usage } });
        signNext();
      }, 1500),
    };
  }

  function cancel(request) {
    queue = [];
    if (signing) {
      clearTimeout(signing.timer);
      mock.emit({ type: 'slg.render.done', item_id: signing.item, status: 'canceled' });
      signNext();
    }
    mock.emit({ type: 'slg.canceled', client_event_id: request });
  }

  const session = (status) => ({
    id: 'call_mock', object: 'realtime.session', status, created_at: Math.floor(Date.now() / 1000), expires_at: null,
  });

  function onClientEvent(event) {
    mock.received.push(event);
    if (!mock.auto) return;
    const line = lineOf(count);
    const item = `item_mock_${count}`;
    if (event.type === 'slg.render') {
      const sentences = event.text.match(/[^.!?]+[.!?]*/g) || [event.text];
      queue.push(...sentences.map((s) => ({ text: s.trim(), request: event.event_id })));
      if (!signing) signNext();
    } else if (event.type === 'slg.cancel') {
      cancel(event.event_id);
    } else if (event.type === 'slr.start') {
      mock.emit({ type: 'slr.started', client_event_id: event.event_id });
      setTimeout(() => mock.emit({
        type: 'slr.transcript.delta', item_id: item, model: 'mock', text: line.slice(0, 20), segments: [],
      }), 600);
    } else if (event.type === 'slr.stop') {
      count += 1;
      mock.emit({ type: 'slr.stopped', client_event_id: event.event_id });
      setTimeout(() => {
        usage += 2.5;
        mock.emit({
          type: 'slr.transcript.done',
          item_id: item,
          model: 'mock',
          text: line,
          segments: [{ id: `seg_${item}`, start: 0, end: 2.5, text: line }],
          confidence: 0.5,
        });
        mock.emit({ type: 'usage.update', usage: { input_seconds: usage } });
      }, 700);
    }
  }

  async function answer(sdp) {
    pc = new RTCPeerConnection();
    pc.ondatachannel = ({ channel: opened }) => {
      channel = opened;
      channel.onmessage = (message) => onClientEvent(JSON.parse(message.data));
      const greet = () => {
        mock.emit({ type: 'session.created', session: session('waiting') });
        if (!mock.auto) return;
        mock.emit({ type: 'session.waiting', queue_position: 1 });
        setTimeout(() => mock.emit({ type: 'session.admitted', session: session('active') }), 700);
      };
      if (channel.readyState === 'open') greet(); else channel.onopen = greet;
    };
    if (avatar) {
      picture = testPicture();
      picture.stream.getTracks().forEach((track) => pc.addTrack(track, picture.stream));
    }
    await pc.setRemoteDescription({ type: 'offer', sdp });
    await pc.setLocalDescription(await pc.createAnswer());
    if (pc.iceGatheringState !== 'complete') {
      await new Promise((resolve) => {
        pc.onicegatheringstatechange = () => { if (pc.iceGatheringState === 'complete') resolve(); };
      });
    }
    return pc.localDescription.sdp;
  }

  // Takes the place of fetch() for the call URL.
  mock.fetch = async (url, init) => {
    mock.requests.push({ method: init.method, url, authorization: init.headers.Authorization });
    if (init.method === 'DELETE') {
      if (signing) clearTimeout(signing.timer);
      signing = null;
      queue = [];
      if (picture) picture.stop();
      channel = null; // a new call must not find the old channel
      if (pc) setTimeout((old) => old.close(), 100, pc); // late events still arrive, as on a network
      return new Response('{"id":"call_mock","deleted":true}', { status: 200 });
    }
    mock.offers.push(init.body);
    return new Response(await answer(init.body), {
      status: 201, headers: { 'Content-Type': 'application/sdp', Location: '/v1/realtime/calls/call_mock' },
    });
  };
  return mock;
}
