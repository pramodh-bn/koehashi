// Recording in the browser. Nothing is recorded before start() or after stop().

const START_MS = 5000;
const VIDEO_TYPES = ['video/mp4;codecs=avc1.42E01E', 'video/webm;codecs=vp8', 'video/webm'];

// 16 kHz mono WAV: a plain format with an exact length.
async function toWav(blob) {
  const rate = 16000;
  const sound = await new OfflineAudioContext(1, 1, rate).decodeAudioData(await blob.arrayBuffer());
  const samples = sound.getChannelData(0);
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at, value) => [...value].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); text(8, 'WAVEfmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, 'data'); view.setUint32(40, samples.length * 2, true);
  samples.forEach((s, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, s)) * 32767, true));
  return new Blob([view], { type: 'audio/wav' });
}

export function createCapture(kind, onLost) {
  const video = kind === 'video';
  let stream = null;
  let recorder = null;

  const capture = {
    get on() { return !!stream; },
    get stream() { return stream; },
    async open() {
      const got = await navigator.mediaDevices.getUserMedia(video
        ? { audio: false, video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 30 } } }
        : { audio: { channelCount: 1 }, video: false });
      stream = got;
      got.getTracks().forEach((track) => track.addEventListener('ended', () => {
        if (stream === got) { capture.close(); onLost(); }
      }));
    },
    close() {
      const old = stream;
      stream = null;
      capture.drop();
      if (old) old.getTracks().forEach((track) => track.stop());
    },
    // Resolves when recording has really begun, which can take a moment. What a
    // person signs before that would be lost.
    async start() {
      const type = video ? VIDEO_TYPES.find((t) => MediaRecorder.isTypeSupported(t)) : undefined;
      recorder = new MediaRecorder(stream, { mimeType: type, videoBitsPerSecond: video ? 2500000 : undefined });
      const current = recorder;
      try {
        await new Promise((resolve, reject) => {
          current.addEventListener('start', resolve);
          current.addEventListener('stop', reject);
          current.addEventListener('error', reject);
          setTimeout(reject, START_MS);
          current.start();
        });
      } catch (err) {
        capture.drop();
        throw err;
      }
    },
    // Resolves to the finished recording.
    async stop() {
      const current = recorder;
      recorder = null;
      const parts = [];
      await new Promise((resolve, reject) => {
        current.addEventListener('dataavailable', (e) => parts.push(e.data));
        current.addEventListener('stop', resolve);
        current.addEventListener('error', () => reject(new Error('recorder')));
        current.stop();
      });
      const blob = new Blob(parts, { type: current.mimeType });
      return video ? blob : toWav(blob);
    },
    drop() {
      if (recorder && recorder.state !== 'inactive') recorder.stop();
      recorder = null;
    },
  };
  return capture;
}
