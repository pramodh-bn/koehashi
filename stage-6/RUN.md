# Koehashi Stage 6: live signing with Sign-Speak IRIS 5

New functionality for the IRIS 5 Hackathon. A Deaf person signs to the camera, checks and corrects the English that comes back, and decides whether it is said aloud. The hearing person replies in text.

**Status: tested offline only.** No live Sign-Speak session has been run with this code yet. Mock mode does no recognition: its text is fixed and starts with `[MOCK]`.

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
5. Type a reply on the hearing side and press **Send reply**.
6. Press **End session**. The camera light should go off.
7. Open **Session record** to see the recognized and approved text side by side.

The whole flow also works with the keyboard alone.

## Live mode (uses Sign-Speak credit)

Run this only when the product owner has approved a live session and the person on camera has agreed.

Live mode sends camera video from the browser straight to Sign-Speak. The key stays in the server, which exchanges it for a short-lived secret that opens one call. The server looks for the key in its own environment first and then, on Windows, in the saved User environment variables. The variable is:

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
- The hearing person's reply is text. There is no signing avatar yet.
- The hearing person types; there is no speech input on this page.
- Speech uses the browser's own voice. If none is installed, the approved text is still shown.
- Text stays in the page and is lost on reload.
- Sign-Speak's score is relative. It is shown as sent and is not a probability of being right.
- One person signs at a time, with one session per browser.
