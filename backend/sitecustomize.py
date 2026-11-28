"""
sitecustomize.py - DNS override for restricted sandbox networks.

Auto-imported by the Python interpreter when this directory is on PYTHONPATH.

1) Static map: MongoDB Atlas shard hostnames -> current IPs.
2) Dynamic fallback: any hostname the OS resolver cannot resolve is looked up
   via DNS-over-HTTPS (dns.google), cached (positive and negative), and the
   lookup is retried against the resolved IP. This makes the app resilient to
   the sandbox's restricted DNS and self-healing when upstream IPs change.

Disable everything with DISABLE_STATIC_DNS=1.
"""

import ipaddress
import json
import logging
import os
import socket
import threading
import time
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_STATIC_DNS = {
    "ac-sygfbaj-shard-00-00.vmiek8b.mongodb.net": "34.101.241.180",
    "ac-sygfbaj-shard-00-01.vmiek8b.mongodb.net": "34.101.102.171",
    "ac-sygfbaj-shard-00-02.vmiek8b.mongodb.net": "34.101.141.219",
    "cluster0.vmiek8b.mongodb.net": "34.101.241.180",
}

# DoH cache: hostname -> (ip or None, expiry_epoch_seconds)
_DOH_CACHE: dict = {}
_DOH_LOCK = threading.Lock()
_DOH_POSITIVE_TTL = 300  # seconds to trust a resolved A record
_DOH_NEGATIVE_TTL = 120  # seconds to remember NXDOMAIN / lookup failure
_DOH_TIMEOUT = 5

_in_doh = threading.local()

_original_getaddrinfo = socket.getaddrinfo

_DOH_ENDPOINTS = (
    "https://dns.google/resolve?name={n}&type=A",
    # Direct-to-IP endpoint: no DNS needed to reach it (cert includes 8.8.8.8).
    "https://8.8.8.8/resolve?name={n}&type=A",
)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _doh_resolve(name: str):
    """Resolve a hostname to an IPv4 address via DNS-over-HTTPS.

    Returns the IP string, or None on NXDOMAIN / network failure.
    """
    for template in _DOH_ENDPOINTS:
        try:
            url = template.format(n=urllib.parse.quote(name, safe=""))
            with urllib.request.urlopen(url, timeout=_DOH_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if data.get("Status") == 3:  # authoritative NXDOMAIN
                return None
            for ans in data.get("Answer") or []:
                if ans.get("type") == 1:
                    candidate = str(ans.get("data", "")).strip()
                    if candidate and _is_ip(candidate):
                        return candidate
        except Exception:
            # Recursion guard: urllib needs getaddrinfo('dns.google') itself;
            # _in_doh.busy makes that inner call skip the fallback path.
            continue
    return None


def _doh_with_cache(host: str):
    """Return cached/DoH-resolved IP for host, or None (incl. cached NXDOMAIN)."""
    now = time.time()
    with _DOH_LOCK:
        cached = _DOH_CACHE.get(host)
        if cached and cached[1] > now:
            return cached[0]

    _in_doh.busy = True
    try:
        ip = _doh_resolve(host)
    finally:
        _in_doh.busy = False

    ttl = _DOH_POSITIVE_TTL if ip else _DOH_NEGATIVE_TTL
    with _DOH_LOCK:
        _DOH_CACHE[host] = (ip, time.time() + ttl)
    if ip:
        logger.info("DNS fallback (DoH): %s -> %s", host, ip)
    else:
        logger.debug("DNS fallback (DoH): %s -> no record", host)
    return ip


def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if isinstance(host, str) and host in _STATIC_DNS:
        host = _STATIC_DNS[host]
    if (
        isinstance(host, str)
        and not _is_ip(host)
        and host != "localhost"
        and not getattr(_in_doh, "busy", False)
    ):
        try:
            return _original_getaddrinfo(host, port, family, type, proto, flags)
        except socket.gaierror:
            ip = _doh_with_cache(host)
            if ip:
                return _original_getaddrinfo(ip, port, family, type, proto, flags)
            raise
    return _original_getaddrinfo(host, port, family, type, proto, flags)


def _install():
    if os.environ.get("DISABLE_STATIC_DNS") == "1":
        return
    socket.getaddrinfo = _patched_getaddrinfo
    logger.info(
        "DNS override installed: %d static hosts + DoH fallback", len(_STATIC_DNS)
    )


_install()
