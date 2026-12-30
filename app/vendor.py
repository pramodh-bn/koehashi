"""The only code that sends anything to Sign-Speak from this server.

The key is sent only to the API address, never to the signed download link, and
never appears in a record or an error. Error text from Sign-Speak is not passed
on; only its short error code is.

Contract: https://docs.sign-speak.com (jobs, inputs, speech, errors, idempotency
and real-time guides, and openapi.json; read 2026-12-29).
"""

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

MAX_ATTEMPTS = 3
MAX_RETRY_WAIT_SECONDS = 30.0
MAX_BYTES = 64 << 20
FILE_READY_SECONDS = 60
JOB_SECONDS = 300
CANCELED_OR_DONE = ("completed", "failed", "canceled")

MESSAGES = {
    "no_answer": "Sign-Speak could not be reached, or did not answer in time.",
    "timed_out": "Sign-Speak did not finish in time.",
    "bad_response": "Sign-Speak sent a reply this program could not use.",
    "too_large": "Sign-Speak sent more data than this program accepts.",
    "bad_download_link": "Sign-Speak gave no usable link for the avatar video.",
    "file_rejected": "Sign-Speak did not accept the uploaded file.",
    "job_failed": "Sign-Speak could not finish this job.",
    "job_canceled": "This job was canceled.",
    "no_text": "Speech to text returned no words, so there is nothing to sign.",
    "text_too_long": "Speech to text returned far more text than was spoken.",
    401: "Sign-Speak did not accept the key.",
    402: "The Sign-Speak account has no credit available.",
    403: "This Sign-Speak key may not do this.",
    429: "Sign-Speak is limiting requests, or the quota is used up.",
}


class VendorError(Exception):
    """Safe to show and save: a short code and our own wording."""

    def __init__(self, code, http_status=None, kind=None):
        message = MESSAGES.get(kind or code) or MESSAGES.get(http_status)
        if not message:
            message = ("Sign-Speak is not available right now." if (http_status or 0) >= 500
                       else "Sign-Speak refused the request.")
        super().__init__(message)
        self.code = code
        self.http_status = http_status

    def public(self):
        return {"code": self.code, "http_status": self.http_status, "message": str(self)}


def short_code(value):
    """Codes and ids only: nothing long, spaced or shaped like a key."""
    ok = isinstance(value, str) and re.fullmatch(r"[\w.:-]{1,128}", value) and "s8k_" not in value
    return value if ok else None


def error_code(raw):
    try:
        return short_code(json.loads(raw.decode("utf-8"))["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return None


def retry_after(headers):
    """Seconds Sign-Speak asks to wait, or None."""
    try:
        return max(0.0, float(headers.get("Retry-After")))
    except (TypeError, ValueError):
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the key to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


class Client:
    def __init__(self, api_key, base_url, poll_seconds=2.0, sleep=time.sleep, clock=time.monotonic, timeout=75):
        self._api_key = api_key
        self._base_url = base_url
        self._poll_seconds = poll_seconds
        self._sleep = sleep
        self._clock = clock
        self._timeout = timeout
        self._local = urllib.parse.urlsplit(base_url).scheme == "http"  # a test stub on this computer
        handlers = [_NoRedirect] + ([urllib.request.ProxyHandler({})] if self._local else [])
        self._opener = urllib.request.build_opener(*handlers)
        self.calls = []  # the caller points this at the step being recorded

    # ---- what the app uses

    def speech(self, body):
        audio, _headers = self._call("POST", "/audio/speech", json_body=body)
        if not audio:
            raise VendorError("bad_response")
        return audio

    def upload(self, name, mime_type, data):
        mark = uuid.uuid4().hex
        # Sign-Speak refuses the upload unless `purpose` comes before `file`.
        head = ('--%s\r\nContent-Disposition: form-data; name="purpose"\r\n\r\ninput\r\n'
                '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                % (mark, mark, name, mime_type)).encode("ascii")
        return self._resource(self._call(
            "POST", "/files", body=head + data + ("\r\n--%s--\r\n" % mark).encode("ascii"),
            headers={"Content-Type": "multipart/form-data; boundary=" + mark}))

    def wait_for_file(self, file, note):
        path = "/files/" + file["id"]
        deadline = self._clock() + FILE_READY_SECONDS
        while True:
            note(file["status"])
            if file["status"] == "ready":
                return file
            if file["status"] == "rejected":
                raise self._reported(file, "file_rejected")
            if self._clock() >= deadline:
                raise VendorError("timed_out")
            self._sleep(self._poll_seconds)
            file = self._resource(self._call("GET", path))

    def run_job(self, path, body, job_record, note):
        """Create the job once and wait for it. A job we give up on is canceled."""
        # With this key, a repeated request returns the same job instead of a
        # second one that costs again.
        job = self._resource(self._call("POST", path, json_body=body, headers={"Idempotency-Key": str(uuid.uuid4())}))
        job_record["id"] = job["id"]
        job_path = "%s/%s" % (path, job["id"])
        deadline = self._clock() + JOB_SECONDS
        try:
            while True:
                note(job["status"])
                if job["status"] in CANCELED_OR_DONE:
                    break
                if self._clock() >= deadline:
                    raise VendorError("timed_out")
                self._sleep(self._poll_seconds)
                job = self._resource(self._call("GET", job_path))
        except BaseException:
            job_record["cancel_http_status"] = self._status_of("POST", job_path + "/cancel")
            raise
        if job["status"] == "failed":
            raise self._reported(job, "job_failed")
        if job["status"] == "canceled":
            raise VendorError("job_canceled")
        return job

    def download(self, url):
        """The avatar video. The link is a temporary secret: never recorded."""
        try:
            parts = urllib.parse.urlsplit(url if isinstance(url, str) else "")
            local = self._local and parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
            usable = parts.hostname and not parts.username and (parts.scheme == "https" or local)
        except ValueError:
            usable = False
        if not usable or not re.fullmatch(r"[\x21-\x7e]+", url):
            raise VendorError("bad_download_link")
        video, _headers = self._call("GET", url, signed_link=True)
        if not video:
            raise VendorError("bad_response")
        return video

    def delete_file(self, file_id):
        """(gone, http status). 404 means it is already gone."""
        status = self._status_of("DELETE", "/files/" + file_id)
        return status in (200, 204, 404), status

    def client_secret(self, body):
        """(status or None, headers, bytes) of one try to open a real-time session."""
        return self._send("POST", self._base_url + "/realtime/client_secrets", self._signed(
            {"Content-Type": "application/json"}), json.dumps(body).encode("utf-8"))

    # ---- plumbing

    def _signed(self, headers):
        return dict(headers, **{"User-Agent": "python-client/1.0", "Authorization": "Bearer " + self._api_key})

    def _status_of(self, method, path):
        """For cleaning up: the outcome matters, but must not hide the first error."""
        try:
            self._call(method, path)
        except VendorError as err:
            return err.http_status
        return self.calls[-1]["http_status"]

    @staticmethod
    def _reported(resource, kind):
        error = resource.get("error")
        return VendorError(short_code(error.get("code") if isinstance(error, dict) else None) or kind, kind=kind)

    @staticmethod
    def _resource(reply):
        try:
            data = json.loads(reply[0].decode("utf-8"))
        except ValueError:
            data = None
        if (not isinstance(data, dict) or not isinstance(data.get("status"), str)
                or not short_code(data.get("id")) or not re.fullmatch(r"[\w-]+", data["id"])):
            raise VendorError("bad_response")
        return data

    def _call(self, method, target, json_body=None, body=None, headers=None, signed_link=False):
        headers = {"User-Agent": "python-client/1.0"} if signed_link else self._signed(headers or {})
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = target if signed_link else self._base_url + target
        shown = "(signed download link)" if signed_link else "/v1" + target
        # Repeating these cannot create or bill anything twice.
        repeatable = method in ("GET", "DELETE") or "Idempotency-Key" in headers
        for attempt in range(1, MAX_ATTEMPTS + 1):
            started = time.monotonic()
            status, reply_headers, raw = self._send(method, url, headers, body)
            code = None if status in (200, 201, 202, 204) else error_code(raw)
            self._log(method, shown, status, code, reply_headers, attempt, started)
            if status in (200, 201, 202, 204):
                if len(raw) > MAX_BYTES:
                    raise VendorError("too_large", status)
                return raw, reply_headers
            error = VendorError(code or ("no_answer" if status is None else "http_%d" % status), status)
            again = (status == 503 or (status == 429 and code != "quota_exceeded")
                     or (status in (None, 500) and repeatable))
            wait = max(2.0 ** (attempt - 1), retry_after(reply_headers) or 0.0)
            if not again or attempt == MAX_ATTEMPTS or wait > MAX_RETRY_WAIT_SECONDS:
                raise error
            self._sleep(wait)
        raise AssertionError("unreachable")

    def _send(self, method, url, headers, body):
        """(status or None when there was no complete answer, headers, bytes)"""
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return response.status, response.headers, response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as err:
            with err:
                try:
                    return err.code, err.headers, err.read(1 << 16)
                except (OSError, http.client.HTTPException):
                    return err.code, err.headers, b""
        except (OSError, http.client.HTTPException):
            return None, {}, b""

    def _log(self, method, shown, status, code, headers, attempt, started):
        last = self.calls[-1] if self.calls else None
        # Repeated successful polls become one line with a count.
        if last and method == "GET" and status == 200 and (last["method"], last["endpoint"], last["http_status"]) == (method, shown, status):
            last["times"] += 1
            return
        self.calls.append({"method": method, "endpoint": shown, "http_status": status, "error_code": code,
                           "attempt": attempt, "times": 1, "ms": round((time.monotonic() - started) * 1000),
                           "request_id": short_code(headers.get("request-id"))})
