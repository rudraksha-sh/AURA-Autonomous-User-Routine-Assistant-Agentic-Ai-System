"""Bounded requests to fixed Google API origins."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import time

import httpx

ORIGINS = {
    "calendar": "https://www.googleapis.com/calendar/v3",
    "identity": "https://www.googleapis.com/oauth2/v2",
    "gmail": "https://gmail.googleapis.com/gmail/v1/users/me",
    "drive": "https://www.googleapis.com/drive/v3",
    "drive_upload": "https://www.googleapis.com/upload/drive/v3",
}


class GoogleFailure(Exception):
    pass


class Rejected(GoogleFailure):
    def __init__(self, status):
        self.status = status


class RateLimited(GoogleFailure):
    def __init__(self, delay):
        self.delay = delay


class Ambiguous(GoogleFailure):
    pass


def _read(response, deadline, limit):
    data = bytearray()
    for chunk in response.iter_bytes(chunk_size=4096):
        data.extend(chunk)
        if len(data) > limit or (deadline is not None and time.monotonic() > deadline):
            raise Ambiguous()
    return data


def _retry_after(response):
    value = response.headers.get("Retry-After", "")
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        return int(value)
    if value:
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is not None:
                return max(0, math.ceil((parsed - datetime.now(timezone.utc)).total_seconds()))
        except (TypeError, ValueError, OverflowError):
            pass
    return 3


def _quota_rejection(response, deadline):
    try:
        if response.headers.get("Content-Encoding", "identity") != "identity":
            return False
        body = json.loads(_read(response, deadline, 8192))
        reasons = body["error"]["errors"]
        return bool(reasons) and all(item["reason"] in {"rateLimitExceeded", "userRateLimitExceeded"}
                                     for item in reasons)
    except (Ambiguous, ValueError, KeyError, TypeError):
        return False


def request(service, token, method, path, *, params=None, body=None, content=None, headers=None, deadline=None, as_text=False, as_bytes=False):
    remaining = (deadline - time.monotonic()) if deadline else 5
    if remaining <= 0:
        raise Ambiguous()
    try:
        with httpx.stream(method, ORIGINS[service] + path, params=params, json=body, content=content,
                          headers={**(headers or {}), "Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
                          follow_redirects=False, trust_env=False, timeout=min(remaining, 4)) as response:
            status = response.status_code
            if status == 429 or (status == 403 and _quota_rejection(response, deadline)):
                raise RateLimited(_retry_after(response))
            if status in {400, 401, 403, 404, 410, 412, 422}:
                raise Rejected(status)
            if not 200 <= status < 300:
                raise Ambiguous()
            if status == 204:
                return {}
            if response.headers.get("Content-Encoding", "identity") != "identity":
                raise Ambiguous()
            data = _read(response, deadline, 524288)
            if as_bytes:
                return bytes(data)
            if as_text:
                return data.decode("utf-8")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise Ambiguous()
            return result
    except (httpx.HTTPError, ValueError):
        raise Ambiguous() from None
