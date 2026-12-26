"""Local web server behind `cs ui`. It runs in the background while a window is open."""
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cs_tool import opener, store, summarize, topics

PAGE = Path(__file__).with_name("ui.html")
MAX_BODY = 64 * 1024
MAX_CLOSED = 50
OPENING_SECONDS = 120  # where the new terminal cannot be watched (WSL)
RETRY_SECONDS = 60


class BadRequest(Exception):
    pass


def title() -> str:
    """Windows and WSL have separate lists, so their windows need separate names."""
    distro = os.environ.get("WSL_DISTRO_NAME") if opener.platform() == "wsl" else None
    return "Open topics - cs" + (" (%s)" % distro if distro else "")


def page() -> bytes:
    text = PAGE.read_text(encoding="utf-8")
    return text.replace("<title>Open topics - cs</title>", "<title>%s</title>" % html.escape(title())).encode("utf-8")


def _info_path():
    return store.home() / "ui.json"


class _Http(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):  # a closed window drops its connections
            super().handle_error(request, client_address)


class Server:
    def __init__(self, port=0, idle=15, first_idle=60, poll=3):
        self.key = secrets.token_urlsafe(24)
        self.idle, self.first_idle, self.poll = idle, first_idle, poll
        self.changed = threading.Condition()
        self.version, self.data = 0, None
        self.clients, self.hidden = 0, False
        self.last_client = None
        self.wake, self.stopping = threading.Event(), threading.Event()
        self.refreshing, self.retry_at, self.errors = threading.Lock(), 0, []
        self.open_lock, self.starting = threading.Lock(), {}  # id -> (shell or None, time)
        self.states, self.asked = None, False
        self.http = _Http(("127.0.0.1", port), _handler(self))
        self.port = self.http.server_address[1]
        # Windows reaches a server inside WSL through "localhost".
        host = "localhost" if opener.platform() == "wsl" else "127.0.0.1"
        self.url = "http://%s:%d/?k=%s" % (host, self.port, self.key)

    # -- lifetime --

    def run(self):
        store.home().mkdir(parents=True, exist_ok=True)
        store.write_json(_info_path(), {"url": self.url, "port": self.port, "key": self.key, "pid": os.getpid()})
        started = time.monotonic()
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        threading.Thread(target=self._watch_states, daemon=True).start()
        try:
            while not self.stopping.is_set():
                self.update()
                quiet_since, limit = (self.last_client, self.idle) if self.last_client else (started, self.first_idle)
                if not self.clients and time.monotonic() - quiet_since > limit:
                    break
                self.wake.wait(self.poll)
                self.wake.clear()
        finally:
            self.http.shutdown()
            self.http.server_close()
            try:
                if json.loads(_info_path().read_text(encoding="utf-8")).get("key") == self.key:
                    _info_path().unlink()
            except (OSError, ValueError):
                pass

    def stop(self):
        self.stopping.set()
        self.wake.set()

    def _watch_states(self):
        """Ask which sessions run in a separate thread, so a slow answer never holds back topics."""
        while not self.stopping.is_set():
            self.states, self.asked = topics.runtime(), True
            for sid in self.states or ():
                self.starting.pop(sid, None)
            self.wake.set()
            asked = time.monotonic()
            while not self.stopping.is_set() and time.monotonic() - asked < (20 if self.hidden else self.poll):
                time.sleep(min(self.poll, 0.5))

    # -- data --

    def payload(self):
        return self.data or {"topics": [], "warnings": [], "updating": False}

    def update(self):
        states = self.states
        views, damaged = topics.snapshot(states, closed=True)
        closed = [v for v in views if v["closed"]][:MAX_CLOSED]
        data = {"topics": [v for v in views if not v["closed"]] + closed,
                "warnings": self.errors + damaged, "updating": self.refreshing.locked()}
        if states is None and self.asked:
            data["warnings"] = ["Could not read which sessions are running."] + data["warnings"]
        with self.changed:
            if data != self.data:
                self.data = data
                self.version += 1
                self.changed.notify_all()

    def refresh(self):
        """Update summaries in the background, one run at a time."""
        if time.monotonic() < self.retry_at or not self.refreshing.acquire(blocking=False):
            return

        def work():
            try:
                states = topics.runtime()
                if states is None:  # Claude may still work in any of them
                    return
                records = [r for r in store.all_records()[0] if r["state"] == "open" and summarize.needs_refresh(r)
                           and states.get(r["id"], {}).get("state") != "running"]
                self.errors = summarize.refresh(records) if records else []
            except Exception as e:
                self.errors = ["summary update failed (%s)" % e]
            finally:
                self.retry_at = time.monotonic() + RETRY_SECONDS if self.errors else 0
                self.refreshing.release()
                self.wake.set()

        threading.Thread(target=work, daemon=True).start()
        self.wake.set()

    # -- actions --

    def act(self, body):
        if not isinstance(body, dict):
            raise BadRequest("not an object")
        action = body.get("action")
        if action == "refresh":
            self.refresh()
        elif action == "visible":
            self.hidden = body.get("value") is False
        elif action == "add":
            store.add_note(self._text(body, required=True))
        elif action == "open":
            return self._open(self._record(body.get("id")))
        elif action in ("done", "reopen"):
            ids = body.get("ids") or [body.get("id")]
            if not isinstance(ids, list):
                raise BadRequest("ids")
            for rec in [self._record(i) for i in ids]:
                store.change(rec["id"], state="done" if action == "done" else "open")
        elif action == "next":
            store.change(self._record(body.get("id"))["id"], manual_next=self._text(body))
        elif action == "status":
            status = body.get("status")
            if status not in ("", "you", "other", "none"):
                raise BadRequest("status")
            person = self._text(body, "person") if status == "other" else ""
            store.change(self._record(body.get("id"))["id"], manual_status=status, manual_person=person)
        else:
            raise BadRequest("action")
        self.wake.set()
        return {"ok": True, "message": ""}

    def _open(self, rec):
        with self.open_lock:
            states = topics.runtime()
            shell, since = self.starting.get(rec["id"], (None, None))
            if since is not None and rec["id"] not in (states or {}):
                # Until the session is listed, its terminal is the only sign that it exists.
                if shell and shell.poll() is None:
                    opener.focus_session({"pid": shell.pid, "name": ""})
                    return {"ok": True, "message": "The session is already opening. Look at its terminal."}
                if not shell and time.monotonic() - since < OPENING_SECONDS:
                    return {"ok": True, "message": "The session is already opening."}
            ok, message = opener.open_topic(
                rec, states, lambda new: self.starting.__setitem__(rec["id"], (new, time.monotonic())))
        self.wake.set()
        return {"ok": ok, "message": message}

    @staticmethod
    def _record(sid):
        if not isinstance(sid, str) or not re.fullmatch(r"[\w-]+", sid):
            raise BadRequest("id")
        try:
            rec = store.load(sid)
        except ValueError:
            rec = None
        if not rec:
            raise BadRequest("unknown topic")
        return rec

    @staticmethod
    def _text(body, name="text", required=False):
        value = body.get(name, "")
        if not isinstance(value, str) or (required and not value.strip()):
            raise BadRequest(name)
        return " ".join(value.split())[:1000]


def _handler(server):
    class Handler(BaseHTTPRequestHandler):
        def _allowed(self, key):
            hosts = ("127.0.0.1:%d" % server.port, "localhost:%d" % server.port)
            ok = self.headers.get("Host") in hosts and hmac.compare_digest((key or "").encode(), server.key.encode())
            if not ok:
                self._send(403, b"forbidden", "text/plain")
            return ok

        def _send(self, code, body, kind):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parts = urlsplit(self.path)
            if not self._allowed(parse_qs(parts.query).get("k", [""])[0]):
                return
            if parts.path == "/":
                self._send(200, page(), "text/html; charset=utf-8")
            elif parts.path == "/ping":
                self._send(200, b"cs", "text/plain")
            elif parts.path == "/events":
                self._events()
            else:
                self._send(404, b"not found", "text/plain")

        def _events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with server.changed:
                server.clients += 1
                server.hidden = False
            server.wake.set()
            seen = 0
            try:
                while not server.stopping.is_set():
                    with server.changed:
                        if server.version == seen:
                            server.changed.wait(1)
                        fresh, seen, data = server.version != seen, server.version, server.data
                    text = "data: %s\n\n" % json.dumps(data, ensure_ascii=False) if fresh else ": ping\n\n"
                    self.wfile.write(text.encode("utf-8"))
                    self.wfile.flush()
            except OSError:
                pass  # the window was closed
            finally:
                with server.changed:
                    server.clients -= 1
                    server.last_client = time.monotonic()
                server.wake.set()

        def do_POST(self):
            if not self._allowed(self.headers.get("X-Cs-Key")):
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if self.path != "/api" or not 0 < size <= MAX_BODY:
                    raise BadRequest("request")
                result, code = server.act(json.loads(self.rfile.read(size))), 200
            except (BadRequest, ValueError) as e:
                result, code = {"ok": False, "message": "bad request: %s" % e}, 400
            except (OSError, subprocess.SubprocessError) as e:
                result, code = {"ok": False, "message": str(e)}, 500
            self._send(code, json.dumps(result).encode("utf-8"), "application/json")

        def log_message(self, *args):
            pass

    return Handler


def running_url():
    """URL of a server that already runs, or None."""
    try:
        info = json.loads(_info_path().read_text(encoding="utf-8"))
        with urllib.request.urlopen("http://127.0.0.1:%d/ping?k=%s" % (info["port"], info["key"]), timeout=3) as r:
            return info["url"] if r.read() == b"cs" else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def start():
    """Return (url, reused). Start a background server if none runs."""
    url = running_url()
    if url:
        return url, True
    store.home().mkdir(parents=True, exist_ok=True)
    _info_path().unlink(missing_ok=True)
    script = Path(__file__).resolve().parent.parent / "cs.py"
    options = {"creationflags": opener.NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" \
        else {"start_new_session": True}
    with open(store.home() / "errors.log", "a", encoding="utf-8") as log:
        subprocess.Popen([sys.executable, str(script), "ui-server"], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=log, env=opener.clean_env(), cwd=str(store.home()), **options)
    for _ in range(100):
        url = running_url()
        if url:
            return url, False
        time.sleep(0.1)
    raise OSError("the window server did not start; see %s" % (store.home() / "errors.log"))
