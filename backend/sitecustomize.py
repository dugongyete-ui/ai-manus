"""DNS resilience layer for the z.ai sandbox.

Some upstream resolvers in this environment intermittently fail to return
records for MongoDB Atlas / Redis Cloud hostnames (errno -5 / -2). This module
patches ``socket.getaddrinfo`` so that when the system DNS fails for a host we
retry via DNS-over-HTTPS (dns.google, then cloudflare-dns.com) before giving
up. Successful lookups are cached on disk to survive short outages.

Set DISABLE_STATIC_DNS=1 to disable the patch entirely.

This file is auto-imported by the Python interpreter when the ``backend``
directory is on ``PYTHONPATH`` (see start scripts).
"""

import json
import logging
import os
import socket
import time
from pathlib import Path

if os.environ.get("DISABLE_STATIC_DNS") == "1":
    pass  # explicitly disabled
else:
    _log = logging.getLogger("sitecustomize.dns")

    _CACHE_PATH = Path(os.environ.get("DNS_CACHE_FILE", "/tmp/.sitecustomize-dns-cache.json"))
    _CACHE_TTL = 300  # seconds
    _CACHE_MAX = 256
    _CACHE: dict[str, tuple[float, list]] = {}

    _DOH_ENDPOINTS = (
        "https://dns.google/resolve?name={host}&type=A",
        "https://cloudflare-dns.com/dns-query?name={host}&type=A",
    )

    def _load_cache() -> None:
        try:
            if _CACHE_PATH.exists():
                raw = json.loads(_CACHE_PATH.read_text())
                now = time.time()
                _CACHE.update({k: v for k, v in raw.items() if isinstance(v, list) and len(v) == 2 and now - v[0] < _CACHE_TTL})
        except Exception:
            pass

    def _save_cache() -> None:
        try:
            now = time.time()
            pruned = {k: v for k, v in list(_CACHE.items())[-_CACHE_MAX:] if now - v[0] < _CACHE_TTL}
            _CACHE_PATH.write_text(json.dumps(pruned))
        except Exception:
            pass

    def _doh_resolve(host: str) -> list[tuple]:
        """Resolve A records via DNS-over-HTTPS. Returns list of sockaddr tuples."""
        import urllib.request

        headers = {"accept": "application/dns-json"}
        last_error: Exception | None = None
        for endpoint in _DOH_ENDPOINTS:
            try:
                url = endpoint.format(host=host)
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    payload = json.loads(resp.read().decode())
                answers = [a["data"] for a in payload.get("Answer", []) if a.get("type") == 1]
                if answers:
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in answers]
            except Exception as e:
                last_error = e
                continue
        if last_error:
            _log.debug("DoH failed for %s: %s", host, last_error)
        return []

    _orig_getaddrinfo = socket.getaddrinfo

    def _patched_getaddrinfo(host, *args, **kwargs):
        host_str = str(host) if host else host
        # Only intercept plain hostname lookups
        if (
            isinstance(host_str, str)
            and host_str
            and not host_str.startswith(("127.", "0.", "::", "["))
            and not _is_ip(host_str)
        ):
            now = time.time()
            cached = _CACHE.get(host_str)
            if cached and now - cached[0] < _CACHE_TTL:
                return list(cached[1])
            try:
                result = _orig_getaddrinfo(host, *args, **kwargs)
                _CACHE[host_str] = (now, list(result))
                return result
            except socket.gaierror as e:
                # System DNS failed - try DoH
                fallback = _doh_resolve(host_str)
                if fallback:
                    _log.info("DNS resolved via DoH for %s", host_str)
                    _CACHE[host_str] = (now, fallback)
                    _save_cache()
                    return fallback
                raise
        return _orig_getaddrinfo(host, *args, **kwargs)

    def _is_ip(host: str) -> bool:
        try:
            socket.inet_pton(socket.AF_INET, host)
            return True
        except OSError:
            pass
        try:
            socket.inet_pton(socket.AF_INET6, host)
            return True
        except OSError:
            return False

    _load_cache()
    socket.getaddrinfo = _patched_getaddrinfo
    _log.info("sitecustomize: DNS DoH-fallback patch active")
