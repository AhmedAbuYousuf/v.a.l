"""Finding nearby LocalSend devices.

1. Multicast: send our info to 224.0.0.167:53317 with announce=true; every device that hears it
   POSTs its info back to our /register endpoint (or answers by multicast with announce=false).
   We also listen, so devices that start later announce themselves to us.
2. Fallback for networks that block multicast (some routers, "AP isolation"): POST /register to
   every address on our /24 subnets. That's what "Search again" does too.
"""
from __future__ import annotations

import json
import socket
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from val.modules.share.protocol import DEFAULT_PORT, MULTICAST_GROUP, Device, local_ipv4s, request_json


class Discovery:
    def __init__(self, info: Callable[[bool], dict], own_fp: Callable[[], str],
                 on_device: Callable[[Device], None], say: Callable[[str], None], mport: int = DEFAULT_PORT):
        self._info = info                 # info(announce) -> our device info dict
        self._own_fp = own_fp
        self._on_device = on_device
        self._say = say
        self._mport = mport
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self.multicast_ok = False

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._stop.clear()
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # share the port with the LocalSend app
            s.bind(("", self._mport))
            joined = 0
            for ip in local_ipv4s():
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                 socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton(ip))
                    joined += 1
                except OSError:
                    pass
            if not joined:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                             socket.inet_aton(MULTICAST_GROUP) + socket.inet_aton("0.0.0.0"))
            s.settimeout(1.0)
            self._sock = s
            self.multicast_ok = True
            threading.Thread(target=self._listen, daemon=True, name="share-discovery").start()
        except OSError as e:
            self.multicast_ok = False
            self._say(f"Share: multicast discovery unavailable ({e}); using network scan instead.")

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    # ------------------------------------------------------------------ announcing
    def announce(self) -> None:
        """Tell everyone we're here, a few times in case a packet is lost (as LocalSend does)."""
        def burst():
            for delay in (0, 0.4, 1.6):
                if self._stop.wait(delay):
                    return
                self._send(self._info(True))
        threading.Thread(target=burst, daemon=True).start()

    def _send(self, msg: dict) -> None:
        data = json.dumps(msg).encode()
        ips = local_ipv4s() or ["0.0.0.0"]
        for ip in ips:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as s:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                    if ip != "0.0.0.0":
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    s.sendto(data, (MULTICAST_GROUP, self._mport))
            except OSError:
                pass

    # ------------------------------------------------------------------ listening
    def _listen(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            if not isinstance(msg, dict) or msg.get("fingerprint") == self._own_fp():
                continue
            dev = Device.from_info(msg, addr[0])
            self._on_device(dev)
            if msg.get("announce") or msg.get("announcement"):
                threading.Thread(target=self._answer, args=(dev,), daemon=True).start()

    def _answer(self, dev: Device) -> None:
        """Reply to an announcement: over HTTP if we can reach them, otherwise by multicast."""
        try:
            status, _ = request_json(dev.ip, dev.port, dev.protocol, "POST", "/register", self._info(False), timeout=3)
            if status == 200:
                return
        except OSError:
            pass
        self._send(self._info(False))

    # ------------------------------------------------------------------ scanning
    def scan(self, port: int = DEFAULT_PORT) -> int:
        """Ask every address on our /24 networks. Returns how many devices answered."""
        targets = []
        for ip in local_ipv4s():
            base = ip.rsplit(".", 1)[0]
            targets += [f"{base}.{n}" for n in range(1, 255) if f"{base}.{n}" != ip]
        found = 0

        def probe(ip: str) -> bool:
            if self._stop.is_set():
                return False
            for proto in ("https", "http"):
                try:
                    status, info = request_json(ip, port, proto, "POST", "/register", self._info(False), timeout=0.8)
                except ssl.SSLError:
                    continue       # something answered but not with TLS: it may speak plain HTTP
                except OSError:
                    return False   # nothing there
                if status == 200 and info and info.get("fingerprint") != self._own_fp():
                    info.setdefault("port", port)
                    info.setdefault("protocol", proto)
                    self._on_device(Device.from_info(info, ip))
                    return True
                return False
            return False

        if targets:
            with ThreadPoolExecutor(max_workers=48) as pool:
                found = sum(1 for ok in pool.map(probe, targets) if ok)
        return found
