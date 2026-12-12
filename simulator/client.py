"""HTTP client for POST /api/v1/telemetry, with safe retries.

Uses httpx (already a pinned project dependency; no new package).

Outcome of one reading (Submission.outcome):
    stored         HTTP 200: the API stored it.
    stored_before  HTTP 409 "already been processed" on a RETRY after a
                   timeout, connection error or HTTP 500: an earlier
                   attempt of this same payload was stored but its
                   response was lost. The predictions are not available.
    rejected       The API refused it (401, 403, 409, 422, 503, other).
                   Never retried.
    failed         No confirmation after all attempts (timeouts,
                   connection errors, HTTP 500). Not stored as far as the
                   simulator knows.

Retries: only after a timeout, a connection error or HTTP 500 (the
backend rolls a failed submission back). Each retry sends exactly the
same bytes: same sequence number, same timestamp, same readings.

The key is sent in the X-Device-Key header and never printed or logged.
"""

import json
import time
from dataclasses import dataclass

import httpx

from simulator.device import TELEMETRY_PATH

DUPLICATE_TEXT = "already been processed"
OUT_OF_ORDER_TEXT = "must be greater than the last accepted sequence"


@dataclass
class Submission:
    outcome: str
    status_code: int = None
    attempts: int = 0
    body: dict = None
    message: str = ""

    @property
    def stored(self):
        return self.outcome in ("stored", "stored_before")


def _detail(response):
    try:
        body = response.json()
    except ValueError:
        return None, response.text[:200]
    if isinstance(body, dict):
        return body, body.get("detail")
    return body, None


def _describe_422(detail):
    if not isinstance(detail, list):
        return str(detail)
    return "; ".join(
        f"{'.'.join(str(p) for p in item.get('loc', [])[1:])}: "
        f"{item.get('msg', '')}" for item in detail if isinstance(item, dict))


REJECTION_MESSAGES = {
    401: "Missing or wrong simulator key: check SMART_HOME_SIMULATOR_API_KEY "
         "matches the backend's key.",
    403: "This device ID is registered as an ESP32 device; use another "
         "SMART_HOME_SIMULATOR_DEVICE_ID.",
    503: "Telemetry is not configured on the backend: start it with "
         "SMART_HOME_SIMULATOR_API_KEY set.",
}


class TelemetryClient:

    def __init__(self, api_url, api_key, connect_timeout=3.0,
                 read_timeout=10.0, max_attempts=3, retry_delay=1.0,
                 http=None, sleep=time.sleep):
        if not api_key:
            raise ValueError("A simulator key is required.")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._api_key = api_key
        self.max_attempts = max_attempts
        self.retry_delay = retry_delay
        self._sleep = sleep
        self._own_http = http is None
        self.http = http or httpx.Client(
            base_url=api_url,
            timeout=httpx.Timeout(read_timeout, connect=connect_timeout),
        )

    def __repr__(self):
        return f"TelemetryClient(base_url={str(self.http.base_url)!r})"

    def close(self):
        if self._own_http:
            self.http.close()

    def submit(self, payload):
        """Send one reading; retry the identical payload if the outcome
        is unknown. Returns a Submission."""
        content = json.dumps(payload, allow_nan=False)
        headers = {"X-Device-Key": self._api_key,
                   "Content-Type": "application/json"}
        uncertain = False          # an earlier attempt may have been stored
        last_problem = ""

        for attempt in range(1, self.max_attempts + 1):
            if attempt > 1:
                self._sleep(self.retry_delay)
            try:
                response = self.http.post(TELEMETRY_PATH, content=content,
                                          headers=headers)
            except httpx.TimeoutException:
                uncertain = True
                last_problem = "timed out"
                continue
            except httpx.TransportError as error:
                # A connection that was never made cannot have stored
                # anything, but a broken one might have: treat as unknown
                uncertain = True
                last_problem = f"connection problem ({type(error).__name__})"
                continue

            status = response.status_code
            body, detail = _detail(response)

            if status == 200:
                return Submission("stored", status, attempt, body,
                                  "Accepted and stored.")
            if status == 500:
                uncertain = True
                last_problem = "server error (HTTP 500)"
                continue
            if status == 409:
                text = str(detail or "")
                if DUPLICATE_TEXT in text and uncertain:
                    return Submission(
                        "stored_before", status, attempt, body,
                        "Duplicate on retry: an earlier attempt of this "
                        "same reading was stored, but its response was "
                        "lost (predictions not available).")
                if DUPLICATE_TEXT in text:
                    message = ("Sequence already used for this device. The "
                               "reading was NOT stored and is not resent "
                               "with another number.")
                elif OUT_OF_ORDER_TEXT in text:
                    message = ("Sequence is not greater than the device's "
                               "last stored sequence. The reading was NOT "
                               "stored.")
                else:
                    message = f"Conflict: {text}"
                return Submission("rejected", status, attempt, body, message)
            if status == 422:
                return Submission(
                    "rejected", status, attempt, body,
                    "Invalid reading (a simulator bug): "
                    + _describe_422(detail))
            return Submission(
                "rejected", status, attempt, body,
                REJECTION_MESSAGES.get(status, f"HTTP {status}: {detail}"))

        return Submission(
            "failed", None, self.max_attempts, None,
            f"No confirmation after {self.max_attempts} attempts (last: "
            f"{last_problem}). Not counted as stored.")
