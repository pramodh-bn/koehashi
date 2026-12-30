const banner = document.getElementById('mode-banner');
const badge = document.getElementById('mode-badge');
try {
  const answer = await fetch('/config');
  if (!answer.ok) throw new Error();
  const config = await answer.json();
  const live = config.mode === 'live';
  if (config.separate_visitors) {
    document.getElementById('where').textContent = 'in two windows of the same browser';
    document.getElementById('sharing').textContent = 'Your conversation is only in this browser. Other visitors have their own, and cannot see yours.';
    if (!live) document.getElementById('kept').textContent = 'It does not save the text of the two pages either.';
  }
  banner.className = `banner ${live ? 'live' : 'mock'}`;
  badge.className = `badge ${live ? 'live' : 'mock'}`;
  badge.textContent = live ? 'LIVE' : 'MOCK';
  banner.textContent = live ? 'LIVE: Sign-Speak does the recognition and the signing, and it can be wrong. Its use costs credit.'
    : 'MOCK MODE: a test. The answers are fixed samples; nothing is recognized or signed.';
} catch {
  banner.className = 'banner off';
  banner.textContent = 'The app is not answering. Reload this page to try again.';
}
