// Tells the server what was pressed or finished on this page: a name and at most
// a number or a fixed word, never what anyone said, signed or typed.
// It never waits for an answer, and a lost report changes nothing.

const held = [];

function report(event) {
  navigator.sendBeacon('/events', new Blob([JSON.stringify(event)], { type: 'application/json' }));
}

function reportHeld() {
  held.splice(0).forEach(report);
}

export function track(event, fields = {}) {
  reportHeld();
  report({ event, path: window.location.pathname, ...fields });
}

// Goes out with the next report, or when the page closes. For a step that must
// itself use no network, such as saving the record of a session.
export function trackLater(event) {
  held.push({ event, path: window.location.pathname });
}

window.addEventListener('pagehide', reportHeld);
