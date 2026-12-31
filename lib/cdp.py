"""Zero-dependency Chrome DevTools Protocol (CDP) client using Python stdlib.

Connects to an existing headless/headed Chrome debugging endpoint (default
http://127.0.0.1:9222 or CHROME_CDP_URL) and runs every task inside an isolated
BrowserContext (disposeOnDetach=True) so shared browser sessions (e.g. other
tools using the same Chrome instance) are never disturbed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from .config import load_dotenv

DEFAULT_CDP_URL = "http://127.0.0.1:9222"
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CDPError(RuntimeError):
    """Raised when CDP connection, handshake, or protocol execution fails."""


def get_cdp_base_url(cdp_url: str | None = None) -> str:
    load_dotenv()
    raw = (cdp_url or os.environ.get("CHROME_CDP_URL") or DEFAULT_CDP_URL).strip()
    return raw.rstrip("/")


def discover_cdp_ws_url(cdp_url: str | None = None, *, timeout: float = 2.5) -> str | None:
    """Resolve browser-level WebSocket debugger URL, or return None if unavailable."""
    base = get_cdp_base_url(cdp_url)
    if not base:
        return None
    if base.startswith(("ws://", "wss://")):
        return base
    version_url = f"{base}/json/version"
    req = urllib.request.Request(version_url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        ws_url = (payload.get("webSocketDebuggerUrl") or "").strip()
        return ws_url or None
    except Exception:
        return None


class _SimpleWSClient:
    """Minimal RFC 6455 text WebSocket client for local Chrome CDP communication."""

    def __init__(self, ws_url: str, *, timeout: float = 30.0) -> None:
        self.ws_url = ws_url
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._connect()

    def _connect(self) -> None:
        parsed = urlparse(self.ws_url)
        if parsed.scheme not in ("ws", "wss"):
            raise CDPError(f"不支持的 CDP WebSocket 协议: {self.ws_url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        raw_sock = socket.create_connection((host, port), timeout=self.timeout)
        raw_sock.settimeout(self.timeout)
        if parsed.scheme == "wss":
            ctx = ssl.create_default_context()
            raw_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        self._sock = raw_sock

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        host_header = f"{host}:{port}"
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)

        header_end = -1
        while header_end < 0:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise CDPError("CDP WebSocket 握手被提前关闭")
            self._buf.extend(chunk)
            header_end = self._buf.find(b"\r\n\r\n")
            if len(self._buf) > 65536 and header_end < 0:
                raise CDPError("CDP WebSocket 握手响应头异常过长")

        raw_header = bytes(self._buf[:header_end]).decode("latin-1", errors="replace")
        del self._buf[: header_end + 4]
        status_line = raw_header.splitlines()[0] if raw_header else ""
        if " 101 " not in status_line:
            raise CDPError(f"CDP WebSocket 握手失败: {status_line}")

        expected_accept = base64.b64encode(
            hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        accept_ok = False
        for line in raw_header.splitlines()[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "sec-websocket-accept" and v.strip() == expected_accept:
                    accept_ok = True
                    break
        if not accept_ok:
            raise CDPError("CDP WebSocket Sec-WebSocket-Accept 校验失败")

    def _read_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise CDPError("CDP WebSocket 连接已断开")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self._sock is not None
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self, *, timeout: float | None = None) -> str:
        assert self._sock is not None
        old_timeout = self._sock.gettimeout()
        if timeout is not None:
            self._sock.settimeout(timeout)
        try:
            chunks: list[bytes] = []
            while True:
                head = self._read_exact(2)
                fin = (head[0] & 0x80) != 0
                opcode = head[0] & 0x0F
                masked = (head[1] & 0x80) != 0
                length = head[1] & 0x7F
                if length == 126:
                    length = struct.unpack("!H", self._read_exact(2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", self._read_exact(8))[0]
                mask_key = self._read_exact(4) if masked else b""
                payload = self._read_exact(length) if length else b""
                if masked and payload:
                    payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

                if opcode == 0x9:  # Ping -> Pong
                    self._send_frame(0xA, payload)
                    continue
                if opcode == 0xA:  # Pong
                    continue
                if opcode == 0x8:  # Close
                    raise CDPError("CDP WebSocket 收到关闭帧")
                if opcode in (0x1, 0x2, 0x0):
                    chunks.append(payload)
                    if fin:
                        return b"".join(chunks).decode("utf-8", errors="replace")
        finally:
            if timeout is not None and self._sock is not None:
                self._sock.settimeout(old_timeout)

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None


class CDPSession:
    """Browser-level CDP session managing JSON-RPC calls and isolated target contexts."""

    def __init__(self, ws_url: str, *, timeout: float = 30.0) -> None:
        self._ws = _SimpleWSClient(ws_url, timeout=timeout)
        self._next_id = 0
        self._events: list[dict] = []

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        msg: dict[str, Any] = {"id": req_id, "method": method}
        if params:
            msg["params"] = params
        if session_id:
            msg["sessionId"] = session_id
        self._ws.send_text(json.dumps(msg, ensure_ascii=False))

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CDPError(f"CDP 调用超时 ({method})")
            raw = self._ws.recv_text(timeout=remaining)
            data = json.loads(raw)
            if data.get("id") == req_id:
                if "error" in data:
                    err = data["error"]
                    raise CDPError(f"CDP {method} 失败: {err.get('message', err)}")
                return data.get("result") or {}
            if "method" in data:
                self._events.append(data)

    def wait_for_event(
        self,
        method: str,
        *,
        session_id: str | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any] | None:
        def _matches(ev: dict[str, Any]) -> bool:
            if ev.get("method") != method:
                return False
            if session_id and ev.get("sessionId") != session_id:
                return False
            return True

        for idx, ev in enumerate(self._events):
            if _matches(ev):
                return self._events.pop(idx)

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                raw = self._ws.recv_text(timeout=remaining)
            except socket.timeout:
                return None
            data = json.loads(raw)
            if _matches(data):
                return data
            if "method" in data:
                self._events.append(data)

    def evaluate(
        self,
        expression: str,
        *,
        session_id: str,
        await_promise: bool = True,
        timeout: float = 30.0,
    ) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
            },
            session_id=session_id,
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            exc = res["exceptionDetails"]
            desc = (exc.get("exception") or {}).get("description") or exc.get("text") or str(exc)
            raise CDPError(f"页面 JS 执行异常: {desc[:300]}")
        return (res.get("result") or {}).get("value")

    def close(self) -> None:
        self._ws.close()


def cdp_open_page_and_eval(
    url: str,
    js_expression: str,
    *,
    wait_for_js: str | None = None,
    wait_timeout: float = 15.0,
    post_load_wait: float = 0.0,
    cdp_url: str | None = None,
    timeout: float = 45.0,
) -> tuple[str, Any]:
    """Open url in an isolated incognito BrowserContext, evaluate js_expression, and clean up."""
    ws_url = discover_cdp_ws_url(cdp_url)
    if not ws_url:
        raise CDPError(f"未检测到可用的 Chrome CDP 端口 ({get_cdp_base_url(cdp_url)})")

    cdp = CDPSession(ws_url, timeout=timeout)
    context_id = ""
    target_id = ""
    try:
        ctx = cdp.call("Target.createBrowserContext", {"disposeOnDetach": True}, timeout=10.0)
        context_id = ctx.get("browserContextId", "")
        target_params: dict[str, Any] = {"url": "about:blank"}
        if context_id:
            target_params["browserContextId"] = context_id
        target = cdp.call("Target.createTarget", target_params, timeout=10.0)
        target_id = target["targetId"]

        attached = cdp.call(
            "Target.attachToTarget",
            {"targetId": target_id, "flatten": True},
            timeout=10.0,
        )
        session_id = attached["sessionId"]

        cdp.call("Page.enable", session_id=session_id, timeout=10.0)
        cdp.call("Runtime.enable", session_id=session_id, timeout=10.0)
        cdp.call("Page.navigate", {"url": url}, session_id=session_id, timeout=15.0)
        cdp.wait_for_event("Page.domContentEventFired", session_id=session_id, timeout=min(wait_timeout, 20.0))

        if wait_for_js:
            deadline = time.monotonic() + wait_timeout
            ready = False
            while time.monotonic() < deadline:
                if cdp.evaluate(f"Boolean({wait_for_js})", session_id=session_id, await_promise=False, timeout=5.0):
                    ready = True
                    break
                time.sleep(0.25)
            if not ready:
                raise CDPError(f"等待页面条件超时: {wait_for_js}")

        if post_load_wait > 0:
            time.sleep(post_load_wait)

        final_url = cdp.evaluate("window.location.href", session_id=session_id, await_promise=False, timeout=5.0) or url
        value = cdp.evaluate(js_expression, session_id=session_id, await_promise=True, timeout=timeout)
        return str(final_url), value
    finally:
        if target_id:
            try:
                cdp.call("Target.closeTarget", {"targetId": target_id}, timeout=5.0)
            except Exception:
                pass
        if context_id:
            try:
                cdp.call("Target.disposeBrowserContext", {"browserContextId": context_id}, timeout=5.0)
            except Exception:
                pass
        cdp.close()


def cdp_fetch_rendered_html(
    url: str,
    *,
    cdp_url: str | None = None,
    wait_sec: float = 2.0,
    timeout: float = 30.0,
) -> tuple[str, str]:
    """Load url via Chrome CDP (following JS redirects) and return (final_url, outerHTML)."""
    is_gnews = "news.google.com" in urlparse(url).netloc.lower()
    wait_js = None
    if is_gnews:
        wait_js = "window.location.hostname !== 'news.google.com' && document.readyState !== 'loading'"
    final_url, html_doc = cdp_open_page_and_eval(
        url,
        "document.documentElement ? document.documentElement.outerHTML : ''",
        wait_for_js=wait_js,
        wait_timeout=12.0 if is_gnews else 15.0,
        post_load_wait=wait_sec,
        cdp_url=cdp_url,
        timeout=timeout,
    )
    return final_url, str(html_doc or "")
