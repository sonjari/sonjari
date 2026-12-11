"""로컬 엔진 요청만 프록시를 건너뛴다."""

import ipaddress
import urllib.request
from urllib.parse import urlsplit

import httpx


def is_loopback(url: str) -> bool:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme not in {"http", "https"}:
        return False
    if host.rstrip(".") == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _EngineProxyHandler(urllib.request.ProxyHandler):
    def proxy_open(self, req, proxy, type):
        if is_loopback(req.full_url):
            return None
        return super().proxy_open(req, proxy, type)


def urlopen(request, *, timeout):
    url = request.full_url if isinstance(request, urllib.request.Request) else request
    if is_loopback(url):
        return urllib.request.build_opener(_EngineProxyHandler()).open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def client(base_url: str, **kwargs):
    if is_loopback(base_url):
        host = urlsplit(base_url).hostname
        pattern = f"all://[{host}]" if ":" in host else f"all://{host}"
        return httpx.Client(mounts={pattern: None}, **kwargs)
    return httpx.Client(**kwargs)


def request(method: str, url: str, *, timeout: float, **kwargs):
    with client(url, timeout=timeout) as connection:
        return connection.request(method, url, **kwargs)
