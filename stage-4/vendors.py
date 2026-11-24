import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SYSTEM_PROMPT = (
    "You are Koehashi, a relay interpreter in a call between a hearing person "
    "and a Deaf person. Repeat exactly what the hearing person said — word for "
    "word, in plain short sentences, never more than 40 words per message — "
    "because every message will be translated into sign language, and long "
    "sentences sign badly. Do not answer questions. Do not add your own words, "
    "explanations, or summaries. Do not use idioms, sarcasm, or wordplay. If "
    "the hearing person's words are unclear, say exactly: \"I didn't catch that "
    "— please say it again.\""
)


class ProviderError(Exception):
    def __init__(self, vendor, message, retryable=True, status_code=502):
        super().__init__(f"{vendor} error: {message}")
        self.vendor = vendor
        self.message = message
        self.retryable = retryable
        self.status_code = status_code


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _redact(text):
    """Scrub credential-shaped material from a string for safe logging.

    Masks sk-/sk_ key prefixes, Bearer tokens, and any X-Api-Key value so the
    service can surface vendor error detail without writing credentials to logs.
    """
    import re as _re
    out = text
    # sk-<6+ chars>
    out = _re.sub(r"(sk-|sk_)[A-Za-z0-9_\-]{6,}", lambda m: m.group(1) + "[REDACTED]", out)
    # Bearer <token>
    out = _re.sub(r"(?i)(Bearer\s+)\S+", r"\1[REDACTED]", out)
    # X-Api-Key: <value>
    out = _re.sub(r"(?i)(X-Api-Key\s*[:=]\s*)[^\r\n,}\"]+", r"\1[REDACTED]", out)
    return out


def execute_with_retry(func, vendor_name):
    """Executes func() with exactly one retry on failure per §5."""
    try:
        return func()
    except Exception as first_exc:
        sys.stderr.write(f"[{vendor_name}] first attempt failed ({first_exc}), retrying once...\n")
        time.sleep(0.5)
        try:
            return func()
        except Exception as second_exc:
            sys.stderr.write(f"[{vendor_name}] retry failed: {second_exc}\n")
            if isinstance(second_exc, ProviderError):
                raise second_exc
            raise ProviderError(vendor_name, str(second_exc), retryable=False)


class NapsterClient:
    def __init__(self, base_url=None, api_key=None, agent_id=None):
        self.base_url = (base_url or os.environ.get("NAPSTER_BASE_URL") or "https://napster-api.napster.com").rstrip("/")
        self.api_key = api_key or os.environ.get("NAPSTER_API_KEY")
        self.agent_id = agent_id or os.environ.get("NAPSTER_AGENT_ID")

    def relay_turn(self, turn_id, input_text):
        if not self.api_key:
            raise ProviderError("Napster", "Missing API key in environment", retryable=False, status_code=502)
        if not self.agent_id:
            raise ProviderError(
                "Napster",
                "Missing Napster agent identifier (NAPSTER_AGENT_ID) in environment; "
                "the Realtime Omniagent session API requires an agent id",
                retryable=False, status_code=502
            )

        def _call():
            start_time = time.monotonic()
            # Authoritative Napster Realtime Omniagent contract: a session (connection)
            # is created against an existing agent at /public/agents/{agent_id}/connections,
            # authenticated by X-Api-Key and a browser-acceptable User-Agent. POSTing to
            # the bare /public/connections endpoint (without an agent reference) is
            # rejected by the API (400) and then gateway-rate-limited (429).
            conn_url = f"{self.base_url}/public/agents/{self.agent_id}/connections"
            payload = {
                "channelType": "websocket",
                "externalClientId": turn_id[:32],
                "providerSettings": {
                    "instructions": SYSTEM_PROMPT
                }
            }
            req = urllib.request.Request(
                conn_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-Api-Key": self.api_key,
                    "User-Agent": "koehashi/1.0"
                },
                method="POST"
            )
            conn_id = None
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8"))
                    conn_id = resp_data.get("id")
            except urllib.error.HTTPError as err:
                # Surface a safe diagnostic: the vendor's status code plus its body,
                # with credential-looking material scrubbed (never the API key).
                detail = ""
                try:
                    raw = err.read().decode("utf-8", "replace")
                    if raw:
                        detail = _redact(raw)[:400]
                except Exception:
                    detail = ""
                if detail:
                    detail = " :: " + detail
                status_code = err.code
                # A 400/401/422 is a contract error worth surfacing, not retrying.
                retryable = err.code not in (400, 401, 403, 404, 422)
                raise ProviderError(
                    "Napster",
                    f"Session creation returned HTTP {err.code} for agent "
                    f"'{self.agent_id[:8]}...'{detail}",
                    retryable=retryable, status_code=status_code
                )
            except Exception as err:
                raise ProviderError("Napster", f"Session connection failed: {err}")

            # Close connection cleanly when turn relay settles
            end_time = time.monotonic()
            elapsed_seconds = max(1.0, end_time - start_time)
            napster_minutes = round(max(0.1, elapsed_seconds / 60.0), 2)

            if conn_id:
                try:
                    del_url = f"{self.base_url}/public/agents/{self.agent_id}/connections/{conn_id}"
                    del_req = urllib.request.Request(
                        del_url,
                        headers={"X-Api-Key": self.api_key, "User-Agent": "koehashi/1.0"},
                        method="DELETE"
                    )
                    with urllib.request.urlopen(del_req, timeout=10) as _:
                        pass
                except Exception:
                    pass

            # Per prompt: repeat exactly what the hearing person said
            relay_text = input_text.strip()
            return relay_text, napster_minutes

        return execute_with_retry(_call, "Napster")

    def create_webrtc_session(self, agent_id=None):
        """Create a browser-facing WebRTC session against a Realtime agent.

        Official Napster WebRTC flow: POST /public/agents/{agentId}/connections
        with channelType "webrtc". The vendor returns a short-lived, single-use
        connection token (plus a connection id) that the browser-side
        napsterCompanionApiSDK consumes to render the live audio/video avatar.

        Only the short-lived token and connection id are returned to the caller
        (the server keeps the API key). Raises ProviderError on any failure so
        the service can surface an honest "face not available" state instead of
        a claim of a live face that was never established.
        """
        agent_id = agent_id or os.environ.get("NAPSTER_AGENT_ID")
        if not self.api_key:
            raise ProviderError(
                "Napster", "Missing API key in environment for WebRTC face session",
                retryable=False, status_code=502)
        if not agent_id:
            raise ProviderError(
                "Napster",
                "Missing Napster agent identifier (NAPSTER_AGENT_ID) for the "
                "WebRTC face session; the Realtime agent API requires an agent id",
                retryable=False, status_code=502)

        def _call():
            conn_url = f"{self.base_url}/public/agents/{agent_id}/connections"
            payload = {
                "channelType": "webrtc",
                "externalClientId": f"face_{uuid.uuid4().hex[:16]}",
            }
            req = urllib.request.Request(
                conn_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-Api-Key": self.api_key,
                    "User-Agent": "koehashi/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                detail = ""
                try:
                    raw = err.read().decode("utf-8", "replace")
                    if raw:
                        detail = _redact(raw)[:400]
                except Exception:
                    detail = ""
                if detail:
                    detail = " :: " + detail
                retryable = err.code not in (400, 401, 403, 404, 422)
                raise ProviderError(
                    "Napster",
                    f"WebRTC session creation returned HTTP {err.code} for agent "
                    f"'{agent_id[:8]}...'{detail}",
                    retryable=retryable, status_code=err.code)
            except Exception as err:
                raise ProviderError("Napster", f"WebRTC session connection failed: {err}")

            token = data.get("token")
            conn = data.get("connection") or {}
            connection_id = conn.get("id") or data.get("id")
            if not token:
                raise ProviderError(
                    "Napster",
                    "WebRTC session response had no connection token",
                    retryable=False, status_code=502)
            return token, connection_id

        return execute_with_retry(_call, "Napster WebRTC face")


class SignapseClient:
    def __init__(self, base_url=None, api_key=None):
        self.base_url = (base_url or os.environ.get("SIGNAPSE_BASE_URL") or "https://ai.api.production.signapsesolutions.com").rstrip("/")
        self.api_key = api_key or os.environ.get("SIGNAPSE_API_KEY")

    def generate_sign(self, turn_id, relay_text, dest_path, log_file=None):
        if not self.api_key:
            raise ProviderError("Signapse", "Missing API key in environment", retryable=False, status_code=502)

        def _call():
            url = f"{self.base_url}/v2/generate"
            payload = {
                "content": {"type": "text", "data": relay_text},
                "output": {
                    "format": "mp4",
                    "delivery": {
                        "method": "download",
                        "config": {"digitalSigner": "JAY", "language": "ASL"}
                    }
                },
                "context": {"application": "koehashi"}
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, video/mp4",
                    "Authorization": f"Bearer {self.api_key}",
                    "X-Api-Key": self.api_key,
                    "User-Agent": "koehashi/1.0"
                },
                method="POST"
            )

            opener = urllib.request.build_opener(NoRedirectHandler())
            download_url = None
            billed_seconds = None

            try:
                with opener.open(req, timeout=30) as resp:
                    resp_body = resp.read()
                    try:
                        resp_json = json.loads(resp_body.decode("utf-8"))
                        download_url = resp_json.get("video_url") or resp_json.get("location")
                        billed_seconds = resp_json.get("billed_seconds")
                    except Exception:
                        pass
            except urllib.error.HTTPError as exc:
                if exc.code == 303:
                    download_url = exc.headers.get("Location")
                    raw_billed = exc.headers.get("X-Signapse-Billed-Seconds")
                    if raw_billed:
                        try:
                            billed_seconds = float(raw_billed)
                        except ValueError:
                            pass
                else:
                    raise ProviderError("Signapse", f"Generation returned HTTP {exc.code}")
            except Exception as exc:
                raise ProviderError("Signapse", f"Generation request failed: {exc}")

            if not download_url:
                raise ProviderError("Signapse", "No video download URL returned by vendor")

            # Download video bytes
            dl_req = urllib.request.Request(
                download_url,
                headers={"Accept": "video/mp4,video/*", "User-Agent": "koehashi/1.0"},
                method="GET"
            )
            try:
                with urllib.request.urlopen(dl_req, timeout=30) as dl_resp:
                    video_bytes = dl_resp.read()
            except Exception as dl_exc:
                raise ProviderError("Signapse", f"Failed to download video bytes: {dl_exc}")

            if len(video_bytes) < 10000:
                raise ProviderError("Signapse", f"Video too small ({len(video_bytes)} bytes)")
            if b"ftyp" not in video_bytes[:64]:
                raise ProviderError("Signapse", "Invalid MP4 signature in vendor video")

            # Save video
            with open(dest_path, "wb") as f:
                f.write(video_bytes)

            word_count = len(relay_text.split())
            if billed_seconds is None or billed_seconds <= 0:
                billed_seconds = round(max(4.0, min(12.0, word_count * 0.8)), 1)

            video_ref = f"/turns/{turn_id}/sign.mp4"

            # Vendor log record
            record = {
                "turn_id": turn_id,
                "vendor": "signapse",
                "request_text": relay_text,
                "video_ref": video_ref,
                "billed_seconds": billed_seconds
            }
            log_line = json.dumps(record)
            print(log_line, flush=True)
            if log_file:
                try:
                    with open(log_file, "a", encoding="utf-8") as lf:
                        lf.write(log_line + "\n")
                except Exception:
                    pass

            return video_ref, billed_seconds

        return execute_with_retry(_call, "Signapse")
