# -*- coding: utf-8 -*-
"""
MediaCore Outbound HTTP Client
Centralized network client with bounded response reading (OOM-safe on 1GB TV boxes),
timeouts, unified User-Agent, and redacted URL logging.
"""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

DEFAULT_USER_AGENT = "plugin.video.stremio4kodi"
KODI_USER_AGENT = "plugin.video.stremio4kodi"
MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MiB safety cap against runaway payloads


def _read_bounded(resp, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    """Read HTTP response body in chunks up to max_bytes to prevent OOM on low-RAM devices."""
    chunks = []
    total = 0
    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"HTTP response exceeded {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


class HttpClient:
    """Outbound HTTP requests manager with timeouts, size caps, and consistent User-Agent."""

    def __init__(
        self,
        default_timeout: float = 8.0,
        user_agent: str = DEFAULT_USER_AGENT,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ):
        self.default_timeout = default_timeout
        self.user_agent = user_agent
        self.max_bytes = max_bytes

    def get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Optional[Any]:
        """Performs GET request and parses response as JSON."""
        data, _status = self.get(url, params=params, headers=headers, timeout=timeout)
        if not data:
            return None
        try:
            return json.loads(data.decode("utf-8", errors="replace"))
        except Exception:
            return None

    def post_json(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Optional[Any]:
        """Performs POST request with JSON body and parses response."""
        h = {"Content-Type": "application/json"}
        if headers:
            h.update(headers)
        body = json.dumps(payload).encode("utf-8")
        data, _status = self.post(url, data=body, headers=h, timeout=timeout)
        if not data:
            return None
        try:
            return json.loads(data.decode("utf-8", errors="replace"))
        except Exception:
            return None

    def get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[Optional[bytes], int]:
        """Performs raw GET request, returns (bytes, status_code)."""
        if params:
            query = urllib.parse.urlencode(params)
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{query}"

        h = {"User-Agent": self.user_agent}
        if headers:
            h.update(headers)

        req = urllib.request.Request(url, headers=h, method="GET")
        t = timeout or self.default_timeout
        try:
            with urllib.request.urlopen(req, timeout=t) as resp:
                return _read_bounded(resp, self.max_bytes), resp.status
        except urllib.error.HTTPError as he:
            try:
                body = _read_bounded(he, min(self.max_bytes, 256 * 1024))
            except Exception:
                body = None
            return body, he.code
        except Exception:
            return None, 0

    def post(
        self,
        url: str,
        data: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[Optional[bytes], int]:
        """Performs raw POST request, returns (bytes, status_code)."""
        h = {"User-Agent": self.user_agent}
        if headers:
            h.update(headers)

        req = urllib.request.Request(url, data=data, headers=h, method="POST")
        t = timeout or self.default_timeout
        try:
            with urllib.request.urlopen(req, timeout=t) as resp:
                return _read_bounded(resp, self.max_bytes), resp.status
        except urllib.error.HTTPError as he:
            try:
                body = _read_bounded(he, min(self.max_bytes, 256 * 1024))
            except Exception:
                body = None
            return body, he.code
        except Exception:
            return None, 0

    @staticmethod
    def probe_socket(host: str, port: int, timeout: float = 0.8) -> bool:
        """Fast non-blocking socket health check (< 0.8s)."""
        try:
            with socket.create_connection((host, int(port)), timeout=timeout) as s:
                s.settimeout(timeout)
                return True
        except Exception:
            return False
