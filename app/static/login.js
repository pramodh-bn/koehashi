const $ = (id) => document.getElementById(id);

$('login').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('btn-enter').disabled = true;
  $('problem').textContent = '';
  try {
    const answer = await fetch('/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: $('code').value }),
    });
    if (answer.ok) { window.location.reload(); return; }
    $('problem').textContent = (await answer.json()).error.message;
  } catch {
    $('problem').textContent = 'The app did not answer. Please try again.';
  }
  $('btn-enter').disabled = false;
  $('code').focus();
});
$('code').focus();
