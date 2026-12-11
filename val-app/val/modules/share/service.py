"""V.A.L as a LocalSend device: receive files (with an Accept / Decline pop-up) and send files.

Everything here runs on background threads. The UI reads `snapshot()` on its poll and calls the
small methods below; nothing here ever blocks the window.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import mimetypes
import os
import re
import secrets
import socket
import ssl
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

from val.modules.share.discovery import Discovery
from val.modules.share.protocol import (API, DEFAULT_PORT, PROTOCOL_VERSION, Device, Identity, connect,
                                        default_alias, device_model, load_identity, local_ipv4s, request_json)

CHUNK = 1024 * 1024
ASK_TIMEOUT = 180          # seconds the sender is kept waiting for Accept / Decline
_ids = itertools.count(1)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_relpath(name: str) -> Path:
    """A sender-supplied file name ("folder/photo.jpg") made safe to save on Windows: no drive
    letters, no "..", no characters Windows refuses."""
    parts = []
    for p in re.split(r"[\\/]+", name or ""):
        p = _BAD.sub("_", p).strip().rstrip(". ")
        if not p or p in (".", ".."):
            continue
        if p.split(".")[0].upper() in _RESERVED:
            p = "_" + p
        parts.append(p[:150])
    return Path(*parts) if parts else Path("file")


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    for n in itertools.count(2):
        q = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not q.exists():
            return q
    raise RuntimeError("unreachable")


# ============================================================================ transfers
@dataclass
class Incoming:
    sender: Device
    files: dict                    # fileId -> file dict from the sender
    pin_ok: bool = True
    id: int = field(default_factory=lambda: next(_ids))
    session: str = field(default_factory=lambda: uuid.uuid4().hex)
    tokens: dict = field(default_factory=dict)
    state: str = "asking"          # asking | receiving | done | declined | missed | cancelled | failed | message
    text: str = ""
    error: str = ""
    dest: Path | None = None
    saved: list = field(default_factory=list)
    done_ids: set = field(default_factory=set)
    got: int = 0
    decided: threading.Event = field(default_factory=threading.Event)
    accept: bool = False
    cancel: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.time)

    @property
    def total(self) -> int:
        return sum(int(f.get("size") or 0) for f in self.files.values())


@dataclass
class Outgoing:
    device: Device
    paths: list                    # [(Path, name to send)]
    text: str | None = None
    id: int = field(default_factory=lambda: next(_ids))
    state: str = "waiting"         # waiting | sending | done | declined | pin | busy | failed | cancelled
    error: str = ""
    sent: int = 0
    total: int = 0
    pin: str | None = None
    wrong_pin: bool = False
    current: str = ""
    session: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)
    conn: object = None


FINISHED = {"done", "declined", "missed", "cancelled", "failed", "message", "busy"}


# ============================================================================ the receiving server
class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"     # on Windows this would let two programs share a port
    request_queue_size = 32

    def __init__(self, addr, handler, service: "ShareService", ctx: ssl.SSLContext | None):
        self.service, self.ctx = service, ctx
        super().__init__(addr, handler)

    def handle_error(self, request, client_address):   # a device that hung up mid-reply isn't news
        pass

    def finish_request(self, request, client_address):
        if self.ctx:                           # TLS handshake on the request's own thread, never the accept loop
            try:
                request.settimeout(15)
                request = self.ctx.wrap_socket(request, server_side=True)
            except (OSError, ssl.SSLError):
                return
        request.settimeout(60)
        super().finish_request(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    def log_message(self, *args):   # quiet
        pass

    # ------------------------------------------------------------------ helpers
    def _reply(self, code: int, body: dict | None = None) -> None:
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _json(self, limit: int = 8 * 1024 * 1024) -> dict | None:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > limit:
            return None
        try:
            v = json.loads(self.rfile.read(n))
        except ValueError:
            return None
        return v if isinstance(v, dict) else None

    def _still_connected(self) -> bool:
        """While the Accept / Decline pop-up is up: has the sender given up (closed the connection)?"""
        import select
        try:
            r, _, _ = select.select([self.connection], [], [], 0)
            if not r:
                return True
            return bool(self.connection.recv(1))
        except (OSError, ValueError):
            return False

    def _route(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        return u.path[len(API):] if u.path.startswith(API) else None, q

    # ------------------------------------------------------------------ endpoints
    def do_GET(self):
        ep, _ = self._route()
        if ep == "/info":
            return self._reply(200, self.server.service.info(False))
        self._reply(404)

    def do_POST(self):
        svc = self.server.service
        ep, q = self._route()
        ip = self.client_address[0]
        if ep == "/register":
            info = self._json()
            if info and info.get("fingerprint") != svc.identity.fingerprint:
                svc._add_device(Device.from_info(info, ip))
            return self._reply(200, svc.info(False))
        if ep == "/prepare-upload":
            body = self._json()
            if not body or not isinstance(body.get("files"), dict) or not isinstance(body.get("info"), dict):
                return self._reply(400, {"message": "Invalid body"})
            code, payload = svc._prepare(body, ip, q.get("pin"), self._still_connected)
            return self._reply(code, payload)
        if ep == "/upload":
            code = svc._receive(self, q, ip)
            return self._reply(code) if code else None
        if ep == "/cancel":
            svc._sender_cancelled(q.get("sessionId", ""), ip)
            return self._reply(200)
        self._reply(404)


# ============================================================================ the service
class ShareService:
    def __init__(self, settings, home: Path, receive_dir: Callable[[], Path], say: Callable[[str], None] = print,
                 port: int = DEFAULT_PORT, multicast: bool = True):
        self.settings = settings
        self.home = home
        self.receive_dir = receive_dir
        self.say = say
        self.want_port = port
        self.multicast = multicast
        self.identity: Identity | None = None
        self.port = 0
        self.visible = False
        self.starting = False
        self.searching = False
        self.error = ""
        self._server: _Server | None = None
        self._discovery: Discovery | None = None
        self._devices: dict[str, Device] = {}
        self._incoming: dict[int, Incoming] = {}
        self._outgoing: dict[int, Outgoing] = {}
        self._order: list[int] = []
        self._lock = threading.RLock()
        self._events: list[dict] = []          # one-off notices for the UI (messages received…)
        self._ips: list[str] = []

    # ------------------------------------------------------------------ settings
    @property
    def alias(self) -> str:
        return (self.settings.get("share_alias") or default_alias()).strip()[:40] or default_alias()

    def _pin(self) -> str | None:
        if not self.settings.get("share_pin_on", False):
            return None
        return str(self.settings.get("share_pin") or "").strip() or None

    def _trusted(self, fp: str) -> bool:
        return bool(self.settings.get("share_auto_accept", True)) and fp in (self.settings.get("share_trusted") or {})

    def trust(self, dev: Device) -> None:
        t = dict(self.settings.get("share_trusted") or {})
        t[dev.fingerprint] = dev.alias
        self.settings.set("share_trusted", t)

    def info(self, announce: bool | None) -> dict:
        d = {"alias": self.alias, "version": PROTOCOL_VERSION, "deviceModel": device_model(), "deviceType": "desktop",
             "fingerprint": self.identity.fingerprint if self.identity else "", "port": self.port or self.want_port,
             "protocol": self.identity.protocol if self.identity else "https", "download": False}
        if announce is not None:
            d["announce"] = announce
            d["announcement"] = announce        # older LocalSend versions read this name
        return d

    # ------------------------------------------------------------------ on / off
    def start(self) -> dict:
        with self._lock:
            if self.visible or self.starting:
                return {"ok": True}
            self.starting, self.error = True, ""
        try:
            if self.identity is None:
                self.identity = load_identity(self.home)
            ctx = self.identity.server_context()
            last = None
            for port in [self.want_port] + list(range(self.want_port + 1, self.want_port + 12)):
                try:
                    srv = _Server(("0.0.0.0", port), _Handler, self, ctx)
                    break
                except OSError as e:   # taken, e.g. by the LocalSend app on this PC
                    last = e
            else:
                raise OSError(f"No free network port near {self.want_port} ({last})")
            self._server, self.port = srv, srv.server_address[1]
            threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True,
                             name="share-server").start()
            if self.port != self.want_port:
                self.say(f"Share: port {self.want_port} is in use (is the LocalSend app open?), using {self.port}.")
            if self.multicast:
                self._discovery = Discovery(self.info, lambda: self.identity.fingerprint, self._add_device, self.say)
                self._discovery.start()
                self._discovery.announce()
                threading.Thread(target=self._first_scan, daemon=True).start()
            self.visible = True
            self._ips = local_ipv4s()
            self.say(f"Share: visible as {self.alias} on port {self.port} ({self.identity.protocol}).")
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            self.error = f"Couldn't start sharing: {e}"
            self.say(self.error)
            return {"ok": False, "error": self.error}
        finally:
            self.starting = False

    def stop(self) -> None:
        with self._lock:
            if not self.visible:
                return
            self.visible = False
            for inc in self._incoming.values():
                if inc.state == "asking":
                    inc.accept = False
                    inc.decided.set()
                elif inc.state == "receiving":
                    inc.cancel.set()
            self._devices = {k: d for k, d in self._devices.items() if d.manual}
        if self._discovery:
            self._discovery.stop()
            self._discovery = None
        if self._server:
            srv, self._server = self._server, None
            threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()
        self.say("Share: hidden.")

    def _first_scan(self) -> None:
        """If multicast found nobody after a few seconds, try the slower network scan once."""
        time.sleep(4)
        if self.visible and not self._devices:
            self.refresh(clear=False)

    def refresh(self, clear: bool = True) -> None:
        """Search again: announce, then scan the local network."""
        if not self.visible or self.searching:
            return
        if clear:
            with self._lock:
                self._devices = {k: d for k, d in self._devices.items() if d.manual}
        self.searching = True
        self._ips = local_ipv4s()

        def run():
            try:
                if self._discovery:
                    self._discovery.announce()
                    self._discovery.scan(DEFAULT_PORT)
            finally:
                self.searching = False
        threading.Thread(target=run, daemon=True).start()

    def renamed(self) -> None:
        if self._discovery:
            self._discovery.announce()

    # ------------------------------------------------------------------ devices
    def _add_device(self, dev: Device) -> None:
        if self.identity and dev.fingerprint == self.identity.fingerprint:
            return
        with self._lock:
            old = self._devices.get(dev.fingerprint)
            if old and old.manual:
                dev.manual = True
            new = old is None
            self._devices[dev.fingerprint] = dev
        if new:
            self.say(f"Share: found {dev.alias} ({dev.ip}).")

    def add_by_ip(self, address: str) -> dict:
        address = (address or "").strip()
        m = re.fullmatch(r"(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?", address)
        if not m:
            return {"ok": False, "error": "Type an IP address like 192.168.1.20"}
        ip, port = m.group(1), int(m.group(2) or DEFAULT_PORT)
        if not self.identity:
            self.identity = load_identity(self.home)
        for proto in ("https", "http"):
            try:
                status, info = request_json(ip, port, proto, "POST", "/register", self.info(False), timeout=4)
            except ssl.SSLError:
                continue
            except OSError:
                break
            if status == 200 and info:
                info["port"], info["protocol"] = info.get("port") or port, info.get("protocol") or proto
                dev = Device.from_info(info, ip, manual=True)
                self._add_device(dev)
                return {"ok": True, "device": dev.to_dict()}
        return {"ok": False, "error": f"No LocalSend device answered at {ip}. Is LocalSend open there, on the same Wi-Fi?"}

    # ------------------------------------------------------------------ receiving
    def _prepare(self, body: dict, ip: str, pin: str | None,
                 alive: Callable[[], bool] = lambda: True) -> tuple[int, dict | None]:
        if not self.visible:
            return 403, {"message": "Not receiving"}
        need = self._pin()
        if need and pin != need:
            return 401, {"message": "PIN required"}
        sender = Device.from_info(body["info"], ip)
        files = {str(k): v for k, v in body["files"].items() if isinstance(v, dict)}
        if not files:
            return 400, {"message": "No files"}
        # A text message: LocalSend sends it as a .txt "file" whose text is in `preview`.
        if all(str(f.get("fileType", "")).startswith("text/") and f.get("preview") is not None for f in files.values()):
            inc = Incoming(sender=sender, files=files, state="message",
                           text="\n\n".join(str(f["preview"]) for f in files.values()))
            with self._lock:
                self._incoming[inc.id] = inc
                self._order.append(inc.id)
                self._events.append({"kind": "message", "from": sender.alias, "id": inc.id})
            self.say(f"Share: message from {sender.alias}.")
            return 204, None
        with self._lock:
            if any(i.state in ("asking", "receiving") for i in self._incoming.values()):
                return 409, {"message": "Blocked by another session"}
            inc = Incoming(sender=sender, files=files)
            self._incoming[inc.id] = inc
            self._order.append(inc.id)
        self._add_device(Device.from_info(body["info"], ip))
        if self._trusted(sender.fingerprint):
            inc.accept = True
        else:
            self.say(f"Share: {sender.alias} wants to send {len(files)} file(s).")
            deadline = time.time() + ASK_TIMEOUT
            while not inc.decided.wait(0.5):
                if not alive():
                    inc.state, inc.error = "cancelled", "The sender cancelled"
                    return 403, None
                if time.time() > deadline:
                    inc.state = "missed"
                    return 403, {"message": "No answer"}
        if not inc.accept or not self.visible:
            if inc.state == "asking":
                inc.state = "declined"
            return 403, {"message": "Declined"}
        inc.dest = self.receive_dir()
        inc.dest.mkdir(parents=True, exist_ok=True)
        inc.tokens = {fid: secrets.token_hex(16) for fid in files}
        inc.state = "receiving"
        inc.started = time.time()
        return 200, {"sessionId": inc.session, "files": inc.tokens}

    def respond(self, accept: bool, trust: bool = False) -> dict:
        """The Accept / Decline pop-up's answer for the request that's waiting."""
        inc = self._asking()
        if not inc:
            return {"ok": False, "error": "Nothing is waiting"}
        if accept and trust:
            self.trust(inc.sender)
        inc.accept = bool(accept)
        if not accept:
            inc.state = "declined"
        inc.decided.set()
        return {"ok": True}

    def _asking(self) -> Incoming | None:
        with self._lock:
            return next((i for i in self._incoming.values() if i.state == "asking"), None)

    def _session(self, sid: str, ip: str) -> Incoming | None:
        with self._lock:
            return next((i for i in self._incoming.values() if i.session == sid and i.sender.ip == ip), None)

    def _receive(self, handler: _Handler, q: dict, ip: str) -> int | None:
        sid, fid, token = q.get("sessionId"), q.get("fileId"), q.get("token")
        if not (sid and fid and token):
            return 400
        inc = self._session(sid, ip)
        if not inc or inc.state != "receiving" or inc.tokens.get(fid) != token or fid in inc.done_ids:
            return 403
        meta = inc.files.get(fid) or {}
        target = unique_path(inc.dest / safe_relpath(str(meta.get("fileName") or fid)))
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        chunked = "chunked" in (handler.headers.get("Transfer-Encoding") or "").lower()
        remaining = int(handler.headers.get("Content-Length") or 0)
        digest = hashlib.sha256() if meta.get("sha256") else None
        try:
            with open(part, "wb") as out:
                for block in (_chunks(handler.rfile) if chunked else _fixed(handler.rfile, remaining)):
                    if inc.cancel.is_set():
                        raise ConnectionAbortedError("cancelled")
                    out.write(block)
                    if digest:
                        digest.update(block)
                    inc.got += len(block)
        except (OSError, ValueError) as e:
            part.unlink(missing_ok=True)
            if inc.cancel.is_set():
                inc.state = "cancelled"
                handler.close_connection = True
                return 500
            inc.state, inc.error = "failed", f"Connection lost while receiving {target.name}"
            self.say(f"Share: receive failed: {e}")
            handler.close_connection = True
            return None
        if digest and digest.hexdigest().lower() != str(meta["sha256"]).lower():
            part.unlink(missing_ok=True)
            return 422
        os.replace(part, target)
        with self._lock:
            inc.saved.append(target)
            inc.done_ids.add(fid)
            if len(inc.done_ids) == len(inc.files) and inc.state == "receiving":
                inc.state = "done"
                self.say(f"Share: received {len(inc.saved)} file(s) from {inc.sender.alias} into {inc.dest}.")
        return 200

    def _sender_cancelled(self, sid: str, ip: str) -> None:
        inc = self._session(sid, ip)
        if inc and inc.state in ("asking", "receiving"):
            inc.cancel.set()
            inc.accept = False
            inc.decided.set()
            inc.state, inc.error = "cancelled", "The sender cancelled"

    # ------------------------------------------------------------------ sending
    def send(self, fingerprint: str, paths: list[tuple[Path, str]] | None = None, text: str | None = None) -> dict:
        with self._lock:
            dev = self._devices.get(fingerprint)
        if not dev:
            return {"ok": False, "error": "That device isn't on the list any more. Search again."}
        if not paths and not (text or "").strip():
            return {"ok": False, "error": "Add something to send first."}
        if not self.identity:
            self.identity = load_identity(self.home)
        out = Outgoing(device=dev, paths=list(paths or []), text=(text or None) if not paths else None)
        out.total = sum(p.stat().st_size for p, _ in out.paths if p.exists()) if out.paths else len((text or "").encode())
        with self._lock:
            self._outgoing[out.id] = out
            self._order.append(out.id)
        threading.Thread(target=self._send_run, args=(out,), daemon=True, name=f"share-send-{out.id}").start()
        return {"ok": True, "id": out.id}

    def send_pin(self, tid: int, pin: str) -> dict:
        out = self._outgoing.get(int(tid))
        if not out or out.state != "pin":
            return {"ok": False, "error": "Nothing is waiting for a PIN"}
        out.pin, out.state, out.wrong_pin = str(pin).strip(), "waiting", False
        threading.Thread(target=self._send_run, args=(out,), daemon=True).start()
        return {"ok": True}

    def retry(self, tid: int) -> dict:
        out = self._outgoing.get(int(tid))
        if not out:
            return {"ok": False, "error": "Not found"}
        if out.paths:
            missing = [p for p, _ in out.paths if not p.exists()]
            if missing:
                return {"ok": False, "error": f"{missing[0].name} isn't there any more."}
        with self._lock:
            if out.device.fingerprint not in self._devices:
                self._devices[out.device.fingerprint] = out.device
        return self.send(out.device.fingerprint, out.paths or None, out.text)

    def _send_run(self, out: Outgoing) -> None:
        dev = out.device
        files: dict[str, dict] = {}
        ids: dict[str, tuple[Path, str]] = {}
        if out.paths:
            for p, name in out.paths:
                fid = uuid.uuid4().hex
                ids[fid] = (p, name)
                st = p.stat()
                files[fid] = {"id": fid, "fileName": name, "size": st.st_size,
                              "fileType": mimetypes.guess_type(name)[0] or "application/octet-stream",
                              "sha256": None, "preview": None,
                              "metadata": {"modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()}}
        else:
            fid = uuid.uuid4().hex
            data = (out.text or "").encode()
            files[fid] = {"id": fid, "fileName": f"{fid}.txt", "size": len(data), "fileType": "text/plain",
                          "sha256": None, "preview": out.text}
        out.state, out.error = "waiting", ""
        try:
            conn = connect(dev.ip, dev.port, dev.protocol, timeout=ASK_TIMEOUT + 30)
            out.conn = conn
            query = "?" + urlencode({"pin": out.pin}) if out.pin else ""
            body = json.dumps({"info": self.info(None), "files": files}).encode()
            conn.request("POST", f"{API}/prepare-upload{query}", body=body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
        except OSError as e:
            if out.cancel.is_set():
                out.state = "cancelled"
            else:
                out.state, out.error = "failed", f"Couldn't reach {dev.alias} ({e.__class__.__name__}). Is LocalSend still open there?"
            return
        if out.cancel.is_set():
            out.state = "cancelled"
            return
        if resp.status == 204:
            out.sent, out.state = out.total, "done"
            self.say(f"Share: sent to {dev.alias}.")
            return
        if resp.status == 401:
            out.wrong_pin = bool(out.pin)
            out.state = "pin"
            return
        if resp.status == 403:
            out.state = "declined"
            return
        if resp.status == 409:
            out.state = "busy"
            return
        if resp.status != 200:
            out.state, out.error = "failed", f"{dev.alias} answered with an error ({resp.status})."
            return
        try:
            answer = json.loads(raw)
            out.session, tokens = answer["sessionId"], answer["files"]
        except (ValueError, KeyError, TypeError):
            out.state, out.error = "failed", "Unexpected answer from the other device."
            return
        out.state = "sending"
        for fid, (p, name) in ids.items():
            if fid not in tokens:
                continue           # the receiver skipped this file
            if out.cancel.is_set():
                break
            out.current = name
            try:
                self._upload(out, p, fid, tokens[fid])
            except Exception as e:  # noqa: BLE001
                if out.cancel.is_set():
                    break
                out.state, out.error = "failed", f"Stopped while sending {name}: {e}"
                self._cancel_remote(out)
                return
        if out.cancel.is_set():
            out.state = "cancelled"
            self._cancel_remote(out)
            return
        out.state, out.current = "done", ""
        self.say(f"Share: sent {len(ids)} file(s) to {dev.alias}.")

    def _upload(self, out: Outgoing, path: Path, fid: str, token: str) -> None:
        dev = out.device
        size = path.stat().st_size
        conn = connect(dev.ip, dev.port, dev.protocol, timeout=60)
        out.conn = conn
        try:
            q = urlencode({"sessionId": out.session, "fileId": fid, "token": token})
            conn.putrequest("POST", f"{API}/upload?{q}")
            conn.putheader("Content-Length", str(size))
            conn.putheader("Content-Type", "application/octet-stream")
            conn.endheaders()
            with open(path, "rb") as f:
                while True:
                    if out.cancel.is_set():
                        return
                    block = f.read(CHUNK)
                    if not block:
                        break
                    conn.send(block)
                    out.sent += len(block)
            resp = conn.getresponse()
            resp.read()
            if resp.status != 200:
                raise RuntimeError(f"the other device answered {resp.status}")
        finally:
            conn.close()

    def _cancel_remote(self, out: Outgoing) -> None:
        if not out.session:
            return
        try:
            request_json(out.device.ip, out.device.port, out.device.protocol, "POST", "/cancel",
                         query={"sessionId": out.session}, timeout=3)
        except OSError:
            pass

    # ------------------------------------------------------------------ actions on the list
    def cancel(self, tid: int) -> None:
        tid = int(tid)
        out = self._outgoing.get(tid)
        if out and out.state not in FINISHED:
            out.cancel.set()
            if out.state == "pin":
                out.state = "cancelled"
            conn = out.conn
            try:   # wakes a send that's waiting for the other side to accept
                if conn is not None and getattr(conn, "sock", None):
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return
        inc = self._incoming.get(tid)
        if inc and inc.state in ("asking", "receiving"):
            inc.cancel.set()
            inc.accept = False
            inc.decided.set()
            inc.state = "cancelled"     # files that already finished are kept

    def clear_finished(self) -> None:
        with self._lock:
            for tid in list(self._order):
                t = self._outgoing.get(tid) or self._incoming.get(tid)
                if t is None or t.state in FINISHED:
                    self._order.remove(tid)
                    self._outgoing.pop(tid, None)
                    self._incoming.pop(tid, None)

    def folder_of(self, tid: int) -> Path | None:
        inc = self._incoming.get(int(tid))
        return inc.dest if inc and inc.dest else None

    def text_of(self, tid: int) -> str:
        inc = self._incoming.get(int(tid))
        return inc.text if inc else ""

    # ------------------------------------------------------------------ for the UI
    def snapshot(self) -> dict:
        with self._lock:
            devices = sorted((d.to_dict() for d in self._devices.values()), key=lambda d: d["alias"].lower())
            rows = []
            for tid in reversed(self._order):
                if tid in self._outgoing:
                    rows.append(self._out_row(self._outgoing[tid]))
                elif tid in self._incoming and self._incoming[tid].state != "asking":
                    rows.append(self._in_row(self._incoming[tid]))
            ask = self._asking()
            events, self._events = self._events, []
        return {"visible": self.visible, "starting": self.starting, "searching": self.searching, "error": self.error,
                "alias": self.alias, "port": self.port or self.want_port,
                "protocol": self.identity.protocol if self.identity else "https",
                "ips": list(self._ips) if self.visible else [], "devices": devices, "transfers": rows,
                "ask": self._ask_dict(ask) if ask else None, "events": events}

    def _ask_dict(self, inc: Incoming) -> dict:
        files = sorted(inc.files.values(), key=lambda f: str(f.get("fileName", "")).lower())
        return {"id": inc.id, "from": inc.sender.alias, "model": inc.sender.model or "", "phone": inc.sender.is_phone,
                "count": len(files), "size": human(inc.total), "dest": str(self.receive_dir()),
                "files": [{"name": str(f.get("fileName") or ""), "size": human(int(f.get("size") or 0)),
                           "type": str(f.get("fileType") or "")} for f in files[:50]],
                "more": max(0, len(files) - 50)}

    @staticmethod
    def _title(names: list[str]) -> str:
        if not names:
            return ""
        return names[0] if len(names) == 1 else f"{len(names)} files"

    def _in_row(self, inc: Incoming) -> dict:
        names = [str(f.get("fileName") or "") for f in inc.files.values()]
        frac = (inc.got / inc.total) if inc.total else None
        texts = {"receiving": "Receiving", "done": "Received", "declined": "Declined", "missed": "No answer",
                 "cancelled": "Cancelled", "failed": "Failed", "message": "Message"}
        if inc.state == "message":
            meta = inc.text if len(inc.text) <= 140 else inc.text[:140] + "…"
            title = f"From {inc.sender.alias} · message"
        else:
            title = f"From {inc.sender.alias} · {self._title(names)}"
            meta = {"receiving": f"{human(inc.got)} of {human(inc.total)}",
                    "done": f"{human(inc.total)} · saved to {inc.dest}",
                    "declined": "You said no.", "missed": "Nobody answered in time.",
                    "cancelled": inc.error or "Stopped. Files that finished were kept.",
                    "failed": inc.error}.get(inc.state, "")
        return {"id": inc.id, "dir": "in", "title": title, "state": inc.state, "state_text": texts.get(inc.state, inc.state),
                "frac": frac if inc.state == "receiving" else None, "meta": meta,
                "can_cancel": inc.state == "receiving", "can_show": bool(inc.saved), "can_copy": inc.state == "message",
                "can_retry": False}

    def _out_row(self, out: Outgoing) -> dict:
        names = [n for _, n in out.paths]
        title = f"To {out.device.alias} · " + (self._title(names) if names else "message")
        frac = (out.sent / out.total) if out.total else None
        pct = int(round((frac or 0) * 100))
        texts = {"waiting": "Waiting for them to accept", "sending": f"Sending {pct}%", "done": "Sent",
                 "declined": "Declined", "pin": "PIN needed", "busy": "Busy", "failed": "Failed", "cancelled": "Cancelled"}
        meta = {"waiting": "They'll see an Accept / Decline pop-up.",
                "sending": f"{human(out.sent)} of {human(out.total)}" + (f" · {out.current}" if out.current and len(names) > 1 else ""),
                "done": human(out.total) if out.paths else "Delivered.",
                "declined": "The other device said no.",
                "pin": "That PIN didn't work. Try again." if out.wrong_pin else f"{out.device.alias} asks for a PIN.",
                "busy": f"{out.device.alias} is already receiving something. Try again in a moment.",
                "failed": out.error, "cancelled": "Stopped."}.get(out.state, "")
        return {"id": out.id, "dir": "out", "title": title, "state": out.state, "state_text": texts.get(out.state, out.state),
                "frac": frac if out.state == "sending" else None, "meta": meta,
                "can_cancel": out.state in ("waiting", "sending", "pin"), "can_show": False, "can_copy": False,
                "can_retry": out.state in ("declined", "busy", "failed", "cancelled"), "need_pin": out.state == "pin"}

    def busy(self) -> bool:
        with self._lock:
            return any(t.state in ("waiting", "sending") for t in self._outgoing.values()) or \
                any(t.state in ("asking", "receiving") for t in self._incoming.values())


def _fixed(rfile, n: int):
    while n > 0:
        block = rfile.read(min(CHUNK, n))
        if not block:
            raise ConnectionError("connection closed early")
        n -= len(block)
        yield block


def _chunks(rfile):
    while True:
        line = rfile.readline(65537)
        size = int(line.split(b";")[0].strip() or b"0", 16)
        if size == 0:
            while rfile.readline(65537) not in (b"\r\n", b"\n", b""):
                pass
            return
        yield from _fixed(rfile, size)
        rfile.readline(3)
