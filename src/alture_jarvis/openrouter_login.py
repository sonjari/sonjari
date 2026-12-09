"""오픈라우터 로그인으로 키 받기 — OAuth PKCE (2026-12-07 대표: 「구글 계정으로 로그인하면 바로 붙게」).

공식 절차(openrouter.ai/docs/guides/overview/auth/oauth · 12-07 확인):
  1) 브라우저로 `https://openrouter.ai/auth?callback_url=…&code_challenge=…&code_challenge_method=S256&state=…`
     — 손님은 오픈라우터에 로그인(구글 등)하고 「허용」을 누른다. 한도(limit)는 손님이 그 화면에서 정한다(우리가 미리 채우지 않음).
  2) 오픈라우터가 `callback_url?code=…&state=…` 로 돌려보낸다. localhost 는 「any port」 허용.
  3) `POST https://openrouter.ai/api/v1/auth/keys {code, code_verifier, code_challenge_method}` → `{"key": …}`. 코드는 10분이면 만료.

지키는 것:
- 돌아오는 문은 이 기기(127.0.0.1)에서만 받고, 한 번 받으면 닫는다 · 10분이 지나면 닫는다.
- `state` 가 다르면 버린다(남의 페이지가 이 문을 두드려도 키를 바꾸지 못하게).
- 받은 키는 OS 보안 저장소에만(`byok` 의 credential) — 파일 · 기록 · 화면에 남기지 않는다.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

AUTH_URL = "https://openrouter.ai/auth"
EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
WAIT_SEC = 600

_DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Sonjari</title>
<body style="font-family:sans-serif;padding:40px"><h2>{title}</h2><p>{body}</p></body>"""


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class OpenRouterLogin:
    def __init__(self, save_key: Callable[[str], None], *, open_url: Callable[[str], Any] | None = None,
                 exchange: Callable[[str, str], str] | None = None) -> None:
        self._save_key = save_key
        self._open_url = open_url or (lambda url: webbrowser.open(url, new=1, autoraise=True))
        self._exchange = exchange or self._http_exchange
        self._lock = threading.Lock()
        self._server: HTTPServer | None = None
        self.state: dict[str, Any] = {"state": "idle"}

    @staticmethod
    def _http_exchange(code: str, verifier: str) -> str:
        reply = httpx.post(EXCHANGE_URL, json={"code": code, "code_verifier": verifier,
                                               "code_challenge_method": "S256"}, timeout=30.0)
        if reply.status_code != 200:
            raise RuntimeError(f"exchange_{reply.status_code}")
        key = (reply.json() or {}).get("key")
        if not isinstance(key, str) or not key.strip():
            raise RuntimeError("exchange_empty")
        return key.strip()

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self.state.get("state") == "waiting" and time.time() > self.state.get("deadline", 0):
                self._close()
                self.state = {"state": "expired"}
            return {k: v for k, v in self.state.items() if k in {"state", "error"}}

    def start(self) -> dict[str, Any]:
        with self._lock:
            self._close()
            verifier = secrets.token_urlsafe(64)
            nonce = secrets.token_urlsafe(24)
            owner = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *_args: Any) -> None:  # 주소 · 코드를 기록에 남기지 않는다
                    return

                def do_GET(self) -> None:  # noqa: N802
                    parts = urlsplit(self.path)
                    if parts.path != "/callback":
                        self.send_response(404)
                        self.end_headers()
                        return
                    query = parse_qs(parts.query)
                    ok, title, body = owner._finish((query.get("code") or [""])[0], (query.get("state") or [""])[0],
                                                    verifier, nonce)
                    page = _DONE_PAGE.format(title=title, body=body).encode("utf-8")
                    self.send_response(200 if ok else 400)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.end_headers()
                    self.wfile.write(page)

            server = HTTPServer(("127.0.0.1", 0), Handler)
            server.timeout = 1.0
            self._server = server
            port = server.server_address[1]
            callback = f"http://localhost:{port}/callback"
            url = AUTH_URL + "?" + urlencode({"callback_url": callback, "code_challenge": _challenge(verifier),
                                              "code_challenge_method": "S256", "state": nonce,
                                              "key_label": "Sonjari"})
            self.state = {"state": "waiting", "deadline": time.time() + WAIT_SEC}
            threading.Thread(target=self._serve, args=(server,), name="openrouter-login", daemon=True).start()
        try:
            self._open_url(url)
        except Exception:  # noqa: BLE001 — 브라우저를 못 열어도 주소는 화면이 연다
            pass
        return {"state": "waiting", "url": url}

    def _serve(self, server: HTTPServer) -> None:
        while True:
            with self._lock:
                if self._server is not server:
                    break
                if time.time() > self.state.get("deadline", 0):
                    self._close()
                    self.state = {"state": "expired"}
                    break
            server.handle_request()
        try:
            server.server_close()
        except OSError:
            pass

    def _finish(self, code: str, state: str, verifier: str, nonce: str) -> tuple[bool, str, str]:
        with self._lock:
            if self.state.get("state") != "waiting":
                return False, "이미 끝난 연결입니다", "손자리 설정에서 다시 눌러 주세요."
            if not secrets.compare_digest(state.encode(), nonce.encode()) or not code:
                # 엉뚱한 요청은 버리되 기다림은 이어 간다(진짜 돌아오는 길을 막지 않게).
                return False, "확인할 수 없는 요청입니다", "손자리 설정에서 다시 눌러 주세요."
            self.state = {"state": "exchanging", "deadline": self.state.get("deadline", 0)}
        try:
            key = self._exchange(code, verifier)
            self._save_key(key)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self.state = {"state": "failed", "error": str(exc)[:40] if str(exc).startswith("exchange_") else "failed"}
                self._close()
            return False, "연결하지 못했습니다", "손자리 설정에서 다시 눌러 주세요."
        with self._lock:
            self.state = {"state": "done"}
            self._close()
        return True, "연결됐습니다", "이 창을 닫고 손자리로 돌아가세요."

    def _close(self) -> None:
        self._server = None
