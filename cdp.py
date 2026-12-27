"""Minimal Chrome/Edge DevTools Protocol client (stdlib + vendored websocket-client).

Used as the "fast lane" for browser tasks: one websocket call reads/computes DOM
state or dispatches batch input, instead of screenshot -> model -> click per step.
"""
from __future__ import annotations

import base64
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

_VENDOR = Path(__file__).resolve().parent / "_vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

import websocket  # type: ignore  # vendored websocket-client


class CDPError(RuntimeError):
    pass


def http_json(port: int, path: str, method: str = "GET", timeout: float = 5.0):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def list_tabs(port: int):
    return [t for t in http_json(port, "/json/list") if t.get("type") == "page"]


def new_tab(port: int, url: str = "about:blank"):
    q = urllib.parse.quote(url, safe="")
    return http_json(port, f"/json/new?{q}", method="PUT")


class CDP:
    def __init__(self, ws_url: str, timeout: float = 30.0):
        self.ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
        self._id = 0

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0):
        self._id += 1
        rid = self._id
        self.ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        old_timeout = self.ws.gettimeout()
        try:
            while time.time() < end:
                self.ws.settimeout(max(0.05, end - time.time()))
                raw = self.ws.recv()
                if not raw:
                    continue
                msg = json.loads(raw)
                if msg.get("id") == rid:
                    if "error" in msg:
                        raise CDPError(f"{method}: {msg['error']}")
                    return msg.get("result", {})
        finally:
            self.ws.settimeout(old_timeout)
        raise TimeoutError(f"CDP {method} timed out after {timeout}s")

    def evaluate(self, expression: str, await_promise: bool = True, timeout: float = 30.0):
        res = self.call(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": await_promise,
             "returnByValue": True, "userGesture": True},
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            text = res["exceptionDetails"].get("text", "")
            detail = (res["exceptionDetails"].get("exception") or {}).get("description", "")
            raise CDPError(f"JS exception: {text} {detail}".strip())
        return res.get("result", {}).get("value")

    def navigate(self, url: str, wait_ms: int = 800):
        self.call("Page.navigate", {"url": url})
        time.sleep(wait_ms / 1000)

    def screenshot(self, path: str | None = None, full: bool = False):
        params = {"format": "png"}
        if full:
            metrics = self.call("Page.getLayoutMetrics")
            cs = metrics.get("cssContentSize") or metrics.get("contentSize")
            if cs:
                params["clip"] = {"x": 0, "y": 0, "width": cs["width"], "height": cs["height"], "scale": 1}
                params["captureBeyondViewport"] = True
        data = self.call("Page.captureScreenshot", params).get("data", "")
        raw = base64.b64decode(data)
        if path:
            Path(path).write_bytes(raw)
        return raw

    def mouse_click(self, x: float, y: float):
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y,
                                               "button": "left", "buttons": 1, "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y,
                                               "button": "left", "buttons": 0, "clickCount": 1})

    def insert_text(self, text: str):
        self.call("Input.insertText", {"text": text})

    def press_key(self, key: str = "Enter", code: str = "Enter", vk: int = 13, modifiers: int = 0):
        for typ in ("rawKeyDown", "keyUp"):
            self.call("Input.dispatchKeyEvent", {"type": typ, "key": key, "code": code,
                                                 "windowsVirtualKeyCode": vk, "modifiers": modifiers})

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def connect_page(port: int, url_contains: str | None = None, index: int = 0) -> CDP:
    tabs = list_tabs(port)
    if url_contains:
        tabs = [t for t in tabs if url_contains in (t.get("url") or "")] or tabs
    if not tabs:
        raise CDPError("no page targets")
    return CDP(tabs[index]["webSocketDebuggerUrl"])
