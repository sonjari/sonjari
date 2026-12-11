import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


@pytest.fixture
def local_and_proxy(monkeypatch):
    def serve(marker):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(marker)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    local, proxy = serve(b"local"), serve(b"proxy")
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy.server_port}")
    monkeypatch.setenv("no_proxy", "")
    monkeypatch.setattr(urllib.request, "_opener", urllib.request.build_opener())
    try:
        yield f"http://127.0.0.1:{local.server_port}/api/version"
    finally:
        for server in (local, proxy):
            server.shutdown()
            server.server_close()


def test_urllib_uses_direct_loopback_and_keeps_proxy_for_other_requests(local_and_proxy):
    from alture_jarvis.engine_http import urlopen

    with urlopen(local_and_proxy, timeout=2) as response:
        assert response.read() == b"local"
    with urlopen("http://engine-proxy-test.invalid/api/version", timeout=2) as response:
        assert response.read() == b"proxy"


def test_httpx_uses_direct_loopback_and_keeps_proxy_for_other_requests(local_and_proxy):
    from alture_jarvis.engine_http import client

    with client(local_and_proxy, timeout=2) as connection:
        assert connection.get(local_and_proxy).content == b"local"
        assert connection.get("http://engine-proxy-test.invalid/api/version").content == b"proxy"
