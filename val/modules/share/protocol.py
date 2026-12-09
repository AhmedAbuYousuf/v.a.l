"""LocalSend protocol v2: who this PC is, what other devices look like, and small network helpers.

Spec: https://github.com/localsend/protocol. In short:
  * Devices find each other with a JSON "announcement" sent to multicast 224.0.0.167:53317 (UDP).
    Whoever hears one replies by POSTing its own info to the announcer's /register endpoint.
  * Files go over HTTPS (self-signed certificate) on port 53317:
    prepare-upload (the receiver accepts or declines) → upload (one POST per file) → cancel.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import http.client
import json
import platform
import socket
import ssl
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

API = "/api/localsend/v2"
MULTICAST_GROUP = "224.0.0.167"
DEFAULT_PORT = 53317
PROTOCOL_VERSION = "2.1"


# ---------------------------------------------------------------------------- this PC
@dataclass
class Identity:
    fingerprint: str
    protocol: str                  # "https" normally; "http" if the cryptography package is missing
    cert_file: Path | None = None
    key_file: Path | None = None

    def server_context(self) -> ssl.SSLContext | None:
        if self.protocol != "https":
            return None
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(self.cert_file), str(self.key_file))
        return ctx


def _make_certificate(cert_file: Path, key_file: Path) -> None:
    """A self-signed certificate, made once and kept, like the LocalSend app does."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "V.A.L LocalSend")])
    now = _dt.datetime.now(_dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - _dt.timedelta(days=1)).not_valid_after(now + _dt.timedelta(days=3650))
            .sign(key, hashes.SHA256()))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def load_identity(folder: Path) -> Identity:
    """This PC's LocalSend identity, kept in <data>/share so other devices recognise it next time."""
    folder.mkdir(parents=True, exist_ok=True)
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    try:
        if not (cert_file.exists() and key_file.exists()):
            _make_certificate(cert_file, key_file)
        der = ssl.PEM_cert_to_DER_cert(cert_file.read_text(encoding="ascii"))
        return Identity(hashlib.sha256(der).hexdigest().upper(), "https", cert_file, key_file)
    except ImportError:
        # Without the cryptography package there's no certificate: fall back to plain HTTP,
        # which LocalSend supports when "Encryption" is off on the other device.
        fp_file = folder / "fingerprint.txt"
        if not fp_file.exists():
            fp_file.write_text(uuid.uuid4().hex.upper(), encoding="ascii")
        return Identity(fp_file.read_text(encoding="ascii").strip(), "http")


def device_model() -> str:
    return {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system(), platform.system() or "PC")


def default_alias() -> str:
    name = socket.gethostname() or "V.A.L"
    return name[:40]


# ---------------------------------------------------------------------------- other devices
@dataclass
class Device:
    fingerprint: str
    alias: str
    ip: str
    port: int = DEFAULT_PORT
    protocol: str = "https"
    model: str = ""
    kind: str = "desktop"          # mobile | desktop | web | headless | server
    manual: bool = False           # added by IP address
    seen: float = field(default_factory=time.time)

    @classmethod
    def from_info(cls, info: dict, ip: str, manual: bool = False) -> "Device":
        try:
            port = int(info.get("port") or DEFAULT_PORT)
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        proto = info.get("protocol") if info.get("protocol") in ("http", "https") else "https"
        return cls(fingerprint=str(info.get("fingerprint") or f"{ip}:{port}"), alias=str(info.get("alias") or ip)[:60],
                   ip=ip, port=port, protocol=proto, model=str(info.get("deviceModel") or ""),
                   kind=str(info.get("deviceType") or "desktop"), manual=manual)

    @property
    def is_phone(self) -> bool:
        return self.kind == "mobile"

    def to_dict(self) -> dict:
        return {"fp": self.fingerprint, "alias": self.alias, "ip": self.ip, "port": self.port,
                "model": self.model or ("Phone" if self.is_phone else "Computer"), "phone": self.is_phone,
                "manual": self.manual}


# ---------------------------------------------------------------------------- network helpers
def local_ipv4s() -> list[str]:
    """This PC's IPv4 addresses on local networks (not loopback, not link-local)."""
    found: list[str] = []
    try:   # the address Windows would use to reach the internet (nothing is actually sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for ip in found:
        if ip not in out and not ip.startswith(("127.", "169.254.", "0.")):
            out.append(ip)
    return out


def client_context() -> ssl.SSLContext:
    """LocalSend devices use self-signed certificates, so there's no authority to check them against."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def connect(ip: str, port: int, protocol: str, timeout: float) -> http.client.HTTPConnection:
    if protocol == "https":
        return http.client.HTTPSConnection(ip, port, timeout=timeout, context=client_context())
    return http.client.HTTPConnection(ip, port, timeout=timeout)


def request_json(ip: str, port: int, protocol: str, method: str, endpoint: str, body: dict | None = None,
                 query: dict | None = None, timeout: float = 5.0) -> tuple[int, dict | None]:
    """One small JSON request. Returns (status, parsed body or None)."""
    conn = connect(ip, port, protocol, timeout)
    try:
        path = API + endpoint + ("?" + urlencode(query) if query else "")
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        return resp.status, parsed if isinstance(parsed, dict) else None
    finally:
        conn.close()
