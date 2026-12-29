# Koehashi Stage 6: live signing with Sign-Speak IRIS 5

New functionality for the IRIS 5 Hackathon. A Deaf person signs to the camera, checks and corrects the English that comes back, and decides whether it is said aloud. The hearing person types a reply, which is shown as text and signed by Sign-Speak's AI avatar.

**Status: live use is not verified.** One live session was tried on 2026-12-29 with an earlier version. Its page record was not saved, so there is no evidence of what was recognized. The avatar has never been used live. Everything else here is tested offline.

Mock mode does no recognition and no signing. Its text is fixed and starts with `[MOCK]`, and its avatar is a moving test picture marked MOCK.

Stage 6 is a separate program. Stages 1-5 do not depend on it, and Stage 5 remains the fallback demonstration.

## Try it offline (default, no key, no cost)

Needs Python 3 (tested with 3.15) and Edge or Chrome. Nothing to install.

```sh
python stage-6/server.py
```

Open http://localhost:8090/ and:

1. Read the notice, then press **I agree - start camera**. The mock keeps the video inside the page.
2. Wait for "ready", press **Start signing**, then **Stop signing**.
3. Compare the recognized text with what you meant. Correct it if needed.
4. Press **Approve and say it**. Only the approved text is spoken.
5. Type a reply of two sentences on the hearing side and press **Send reply**. The text appears at once, and the avatar status follows each sentence. Try **Stop the avatar** and **Sign it again**.
6. Press **End session**. The camera light should go off.
7. Press **Save session record** and open the downloaded file.

The whole flow also works with the keyboard alone.

## Saving the record

The record of a conversation exists only in the page until you press **Save session record**. Reloading or closing the page loses it; in live mode the browser asks first if something is unsaved. Saving works after a session has ended and sends nothing over the network. For a live test, the saved file is the evidence.

- **In the file:** whether it was mock or live, recognized and approved text, replies, model, relative score, segments, seconds used, errors, HTTP statuses, event names and times, and when each session started and ended.
- **Never in the file:** video, keys, session credentials, network addresses or Sign-Speak's own error text.

It contains what people said, so treat it as private and do not commit it.

In live mode the server also prints one numbered line for each session it authorizes. That line does not mean the session connected. To tell what happened, look in the file:

- `opened` in each entry of `sessions` is `true` once Sign-Speak accepts the call request (HTTP 201). The connection can still fail after that, for example with `end` set to `call_failed`.
- `session.created` in `events`, from `sign-speak`, means the connection worked.
- `slr.started` in `events`, from `sign-speak`, means recognition started.

## The signing avatar

- It signs a reply only when the hearing person presses **Send reply** or the Deaf person presses **Sign it again**, and only while a session is open. Each time uses credit in live mode.
- A new reply replaces the one being signed. The older text stays in the conversation list.
- Replies are limited to 1000 characters. A longer one is refused, not cut.
- Sign-Speak can shorten long text before signing it. This app asks it not to.
- If the avatar is off, fails or sends no video, the page says so. The typed reply is always shown.

## Live mode (uses Sign-Speak credit)

Run this only when the product owner has approved a live session and the person on camera has agreed.

Live mode sends camera video, and replies for the avatar, from the browser straight to Sign-Speak. The key stays in the server, which exchanges it for a short-lived secret that opens one call. The server looks for the key in its own environment first and then, on Windows, in the saved User environment variables. The variable is:

```text
SIGN_SPEAK_API_KEY=
```

PowerShell:

```powershell
$env:KOEHASHI_REALTIME_MODE = "live"; python stage-6/server.py
```

> **Warning for testers.** Removing the key from the terminal does not make live mode "unconfigured" on a computer where it is saved for the Windows user: the server finds it there and a click opens a real, billed session. To test the missing-key page, also set `KOEHASHI_KEY_SOURCE=process`. A saved key is never sent to a test address set with `SIGN_SPEAK_BASE_URL`.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `KOEHASHI_REALTIME_MODE` | `mock` | `mock` or `live` |
| `PORT` | `8090` | Port of this page |
| `KOEHASHI_BIND` | `127.0.0.1` | Address to listen on |
| `KOEHASHI_REALTIME_MODEL` | `iris.5.glance` | Recognition model |
| `KOEHASHI_AVATAR` | `on` | `off` opens sessions without the avatar; replies are text only |
| `KOEHASHI_MAX_LIVE_SESSIONS` | `5` | Live sessions allowed until the server restarts |
| `KOEHASHI_MAX_SESSION_SECONDS` | `120` | The page ends a session after this long |
| `KOEHASHI_KEY_SOURCE` | (unset) | `process` turns off the Windows User lookup |
| `KOEHASHI_STAGE5_URL` | `http://localhost:8080/stage-5` | Fallback link |
| `SIGN_SPEAK_BASE_URL` | official address | Local test stub only (`http` on this computer) |

The defaults allow at most 10 live minutes per server run. Restarting the server resets that count, so add up the runs yourself.

## Tests (offline)

```sh
python -m unittest harness.test_stage6
python harness/stage6.py
```

The first command includes the browser checks. The second runs only those and prints one line for each. They use a fake camera, a stand-in for Sign-Speak and a made-up key, and never contact Sign-Speak.

## Known limits

- Live recognition, its delay, its cost and its mistakes have not been measured.
- The avatar's signing has not been checked by anyone, live or otherwise. It is computer-generated and is not a human interpreter.
- Sign-Speak reports each sentence it signs, not when a whole reply is finished.
- If an account cannot use the avatar, a session may fail to open. Set `KOEHASHI_AVATAR=off` to test recognition alone.
- The hearing person types; there is no speech input on this page.
- Speech uses the browser's own voice. If none is installed, the approved text is still shown.
- Text stays in the page and is lost on reload unless you save it.
- Sign-Speak's score is relative. It is shown as sent and is not a probability of being right.
- One person signs at a time, with one session per browser.
