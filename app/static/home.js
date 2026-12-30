const banner = document.getElementById('mode-banner');
const badge = document.getElementById('mode-badge');
try {
  const answer = await fetch('/config');
  if (!answer.ok) throw new Error();
  const live = (await answer.json()).mode === 'live';
  banner.className = `banner ${live ? 'live' : 'mock'}`;
  badge.className = `badge ${live ? 'live' : 'mock'}`;
  badge.textContent = live ? 'LIVE' : 'MOCK';
  banner.textContent = live ? 'LIVE: Sign-Speak does the recognition and the signing, and it can be wrong. Its use costs credit.'
    : 'MOCK MODE: a test. The answers are fixed samples; nothing is recognized or signed.';
} catch {
  banner.className = 'banner off';
  banner.textContent = 'The app is not answering. Reload this page to try again.';
}
