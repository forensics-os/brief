from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
import unittest
import urllib.error
from unittest.mock import patch

from lib import cdp, fetcher, wechat

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _MockCDPServer:
    """Minimal RFC 6455 + CDP server running on 127.0.0.1 for offline protocol tests."""

    def __init__(self, eval_result: object, final_url: str = "https://example.com/article") -> None:
        self.eval_result = eval_result
        self.final_url = final_url
        self.called_methods: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(4)
        self._thread = threading.Thread(target=self._serve_once, daemon=True)
        self._thread.start()

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/devtools/browser/test"

    @staticmethod
    def _send_text(conn: socket.socket, text: str) -> None:
        data = text.encode("utf-8")
        head = bytearray([0x81])
        n = len(data)
        if n < 126:
            head.append(n)
        elif n < 65536:
            head.append(126)
            head.extend(struct.pack("!H", n))
        else:
            head.append(127)
            head.extend(struct.pack("!Q", n))
        conn.sendall(bytes(head) + data)

    @staticmethod
    def _recv_exact(conn: socket.socket, buf: bytearray, n: int) -> bytes:
        while len(buf) < n:
            chunk = conn.recv(4096)
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        out = bytes(buf[:n])
        del buf[:n]
        return out

    def _serve_once(self) -> None:
        conn, _ = self._sock.accept()
        with conn:
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf.extend(chunk)
            idx = buf.find(b"\r\n\r\n")
            req_text = bytes(buf[:idx]).decode("latin-1")
            del buf[: idx + 4]
            ws_key = ""
            for line in req_text.splitlines()[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k.strip().lower() == "sec-websocket-key":
                        ws_key = v.strip()
            accept = base64.b64encode(hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
            )

            while True:
                try:
                    head = self._recv_exact(conn, buf, 2)
                except EOFError:
                    break
                opcode = head[0] & 0x0F
                masked = (head[1] & 0x80) != 0
                length = head[1] & 0x7F
                if length == 126:
                    length = struct.unpack("!H", self._recv_exact(conn, buf, 2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", self._recv_exact(conn, buf, 8))[0]
                mask = self._recv_exact(conn, buf, 4) if masked else b""
                payload = self._recv_exact(conn, buf, length) if length else b""
                if masked:
                    payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
                if opcode == 0x8:
                    break
                if opcode != 0x1:
                    continue

                msg = json.loads(payload.decode("utf-8"))
                req_id = msg["id"]
                method = msg["method"]
                self.called_methods.append(method)
                sid = msg.get("sessionId")

                result: dict = {}
                if method == "Target.createBrowserContext":
                    result = {"browserContextId": "ctx-isolated-1"}
                elif method == "Target.createTarget":
                    result = {"targetId": "tgt-1"}
                elif method == "Target.attachToTarget":
                    result = {"sessionId": "sid-1"}
                elif method == "Page.navigate":
                    self._send_text(conn, json.dumps({"id": req_id, "result": {"frameId": "f1"}}))
                    self._send_text(
                        conn,
                        json.dumps({"method": "Page.domContentEventFired", "sessionId": sid, "params": {}}),
                    )
                    continue
                elif method == "Runtime.evaluate":
                    expr = (msg.get("params") or {}).get("expression", "")
                    if expr.startswith("Boolean("):
                        val: object = True
                    elif expr == "window.location.href":
                        val = self.final_url
                    else:
                        val = self.eval_result
                    result = {"result": {"type": "object", "value": val}}

                self._send_text(conn, json.dumps({"id": req_id, "result": result}, ensure_ascii=False))

    def close(self) -> None:
        self._thread.join(timeout=3.0)
        self._sock.close()


class LinuxCDPTest(unittest.TestCase):
    def test_cdp_isolates_context_and_cleans_up(self) -> None:
        srv = _MockCDPServer(eval_result={"ok": 1}, final_url="https://wechat.doonsec.com/account/")
        try:
            final_u, val = cdp.cdp_open_page_and_eval(
                "https://wechat.doonsec.com/account/",
                "({ok: 1})",
                wait_for_js="typeof window.get_token === 'function'",
                cdp_url=srv.ws_url,
            )
            self.assertEqual(final_u, "https://wechat.doonsec.com/account/")
            self.assertEqual(val, {"ok": 1})
        finally:
            srv.close()

        self.assertIn("Target.createBrowserContext", srv.called_methods)
        self.assertIn("Target.closeTarget", srv.called_methods)
        self.assertIn("Target.disposeBrowserContext", srv.called_methods)

    def test_doonsec_falls_back_to_cdp_without_ego_browser(self) -> None:
        mock_payload = {
            "Mzg4MTcyMTc5Nw==": {
                "code": 0,
                "data": [
                    {
                        "title": "Android 取证数据库解析",
                        "short_url": "https://mp.weixin.qq.com/s/test123",
                        "publish_time": "2027-01-01",
                        "digest": "深入解析 SQLite WAL 与取证提取",
                    }
                ],
            }
        }
        srv = _MockCDPServer(eval_result=mock_payload, final_url="https://wechat.doonsec.com/account/")
        try:
            with (
                patch("lib.wechat.shutil.which", return_value=None),
                patch.dict("os.environ", {"CHROME_CDP_URL": srv.ws_url, "DOONSEC_BROWSER": "auto"}),
            ):
                rows = wechat.fetch_doonsec_wechat_via_ego(
                    [{"name": "小谢取证", "biz": "Mzg4MTcyMTc5Nw==", "topic": "技术研究"}],
                    per_account=3,
                )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "Android 取证数据库解析")
            self.assertEqual(rows[0]["url"], "https://mp.weixin.qq.com/s/test123")
        finally:
            srv.close()

    def test_github_releases_falls_back_to_atom_on_403(self) -> None:
        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>Release notes from volatility3</title>
          <entry>
            <id>tag:github.com,2008:Repository/1/v2.11.0</id>
            <updated>2026-12-20T00:00:00Z</updated>
            <link rel="alternate" type="text/html" href="https://github.com/volatilityfoundation/volatility3/releases/tag/v2.11.0"/>
            <title>v2.11.0</title>
            <content type="html">&lt;p&gt;Added new Linux kernel memory forensics plugins.&lt;/p&gt;</content>
            <author><name>ikelos</name></author>
          </entry>
        </feed>"""

        def fake_http_get(url: str, timeout: int = 20, extra_headers: dict | None = None):
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
            if url.endswith("/releases.atom"):
                return url, atom_xml
            raise AssertionError(f"unexpected url: {url}")

        feed = {
            "id": "gh-volatility3",
            "name": "GitHub Releases: Volatility 3",
            "repo": "volatilityfoundation/volatility3",
            "max_items": 3,
            "region": "overseas",
            "category_hint": "技术研究",
            "entities": ["Volatility"],
            "lang": "en",
        }
        with patch("lib.fetcher.http_get", side_effect=fake_http_get):
            entries = fetcher._fetch_github_releases(feed)
        self.assertEqual(len(entries), 1)
        self.assertIn("volatility3", entries[0].title.lower())
        self.assertEqual(entries[0].url, "https://github.com/volatilityfoundation/volatility3/releases/tag/v2.11.0")
        self.assertIn("Linux kernel memory forensics", entries[0].full_content)

    def test_google_news_wrapper_resolves_via_cdp(self) -> None:
        long_article = (
            "<html><head><title>Nuix Neo Update</title></head><body><article>"
            + ("Digital forensics investigation workflow and evidence processing details. " * 15)
            + "</article></body></html>"
        )
        srv = _MockCDPServer(eval_result=long_article, final_url="https://example.com/nuix-neo-update")
        try:
            with patch.dict("os.environ", {"CHROME_CDP_URL": srv.ws_url}):
                res = fetcher.fetch_article_fulltext("https://news.google.com/rss/articles/CBMiTest")
            self.assertEqual(res["method"], "cdp_redirect")
            self.assertEqual(res["final_url"], "https://example.com/nuix-neo-update")
            self.assertIn("Digital forensics investigation workflow", res["text"])
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
