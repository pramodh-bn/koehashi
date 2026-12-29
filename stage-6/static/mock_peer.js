// Offline stand-in for Sign-Speak. Loaded only in mock mode.
//
// A second RTCPeerConnection in this page answers the call, so the real offer,
// media order, data channel and hang-up code all run without any network
// service. It does not look at the video: its text is fixed and marked [MOCK].

const LINES = [
  '[MOCK] Hello, this is sample text, not recognition.',
  '[MOCK] A second sample sentence for testing.',
];

export function createMockSignSpeak() {
  const mock = {
    auto: true, // tests set this to false and send their own events
    offers: [], // SDP offers received
    requests: [], // { method, url, authorization }
    received: [], // events the page sent
    emit(event) { channel.send(JSON.stringify({ event_id: crypto.randomUUID(), client_event_id: null, ...event })); },
    channelState: () => (channel ? channel.readyState : 'none'),
  };
  let pc = null;
  let channel = null;
  let count = 0;
  let usage = 0;

  const session = (status) => ({
    id: 'call_mock', object: 'realtime.session', status, created_at: Math.floor(Date.now() / 1000), expires_at: null,
  });

  function onClientEvent(event) {
    mock.received.push(event);
    if (!mock.auto) return;
    const line = LINES[count % LINES.length];
    const item = `item_mock_${count}`;
    if (event.type === 'slr.start') {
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
      if (pc) pc.close();
      return new Response('{"id":"call_mock","deleted":true}', { status: 200 });
    }
    mock.offers.push(init.body);
    return new Response(await answer(init.body), {
      status: 201, headers: { 'Content-Type': 'application/sdp', Location: '/v1/realtime/calls/call_mock' },
    });
  };
  return mock;
}
