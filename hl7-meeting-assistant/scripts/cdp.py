"""Minimal Chrome DevTools Protocol helper (python3 + websocket-client).

Usage:
    from cdp import CDP
    c = CDP(target_id)            # from http://localhost:9222/json
    c.eval("document.title")
    c.click(x, y)                  # real mouse events (needed for many Google UIs)
    c.type("hello")                # Input.insertText into the focused element
    c.key("Enter")                 # keyDown/keyUp for a named key
    c.shot("/path/out.png")        # PNG screenshot of the viewport
    c.close()
"""
import base64, fcntl, hashlib, itertools, json, os, tempfile, time
from pathlib import Path
import websocket  # websocket-client

_KEYCODES = {"Enter": 13, "Tab": 9, "Escape": 27, "Backspace": 8, "ArrowDown": 40, "ArrowUp": 38,
             "ArrowLeft": 37, "ArrowRight": 39, "Delete": 46, "Home": 36, "End": 35, "a": 65}


class CDP:
    def __init__(self, target_id, host="localhost:9222", timeout=30):
        # Serialize bundled helpers on a tab, including bounded cross-agent reads.
        # Role ownership still governs who may navigate or mutate that tab.
        self.ws = None
        lock_dir = Path(tempfile.gettempdir()) / f"hl7-cdp-locks-{os.getuid()}"
        lock_dir.mkdir(mode=0o700, exist_ok=True)
        key = hashlib.sha256(f"{host}/{target_id}".encode()).hexdigest()
        self._lock = (lock_dir / (key + ".lock")).open("a")
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Another helper owns this Chromium tab; retry after it releases the tab")
                    time.sleep(0.05)
            self.ws = websocket.create_connection(f"ws://{host}/devtools/page/{target_id}", timeout=timeout,
                                                  suppress_origin=True)
            self._ids = itertools.count(1)
            self.send("Page.enable"); self.send("Runtime.enable"); self.send("DOM.enable")
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def send(self, method, params=None):
        mid = next(self._ids)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def eval(self, expr, await_promise=True):
        r = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": await_promise, "userGesture": True})
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r.get("result", {}).get("value")

    def click(self, x, y, button="left", clicks=1, delay=0.05):
        self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        for _ in range(clicks):
            self.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": button, "clickCount": 1})
            self.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": button, "clickCount": 1})
            time.sleep(delay)

    def click_sel(self, selector, index=0):
        """Click the center of the index-th element matching a CSS selector (scrolls it into view first)."""
        box = self.eval(f"""(() => {{
            const el = document.querySelectorAll({json.dumps(selector)})[{index}];
            if (!el) return null;
            el.scrollIntoView({{block: 'center'}});
            const r = el.getBoundingClientRect();
            return [r.x + r.width/2, r.y + r.height/2];
        }})()""")
        if not box:
            raise RuntimeError(f"no element for {selector}[{index}]")
        time.sleep(0.15)
        self.click(*box)
        return box

    def type(self, text):
        self.send("Input.insertText", {"text": text})

    def key(self, key, modifiers=0):
        code = _KEYCODES.get(key, 0)
        self.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": key, "windowsVirtualKeyCode": code,
                                             "nativeVirtualKeyCode": code, "modifiers": modifiers})
        self.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "windowsVirtualKeyCode": code,
                                             "nativeVirtualKeyCode": code, "modifiers": modifiers})

    def select_all(self):
        # ctrl+a
        self.key("a", modifiers=2)

    def shot(self, path, full=False):
        params = {"format": "png"}
        if full:
            params["captureBeyondViewport"] = True
        data = self.send("Page.captureScreenshot", params)["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))
        return path

    def close(self):
        try:
            if self.ws is not None:
                self.ws.close()
                self.ws = None
        finally:
            if self._lock is not None:
                self._lock.close()
                self._lock = None
