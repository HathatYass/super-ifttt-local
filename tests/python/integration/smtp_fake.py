"""Servidor SMTP local mínimo con STARTTLS real (certificado autofirmado) para probar
el plugin email_smtp de extremo a extremo sin red externa."""
from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import socketserver
import ssl
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def make_cert(folder: Path) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                    x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                       critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    crt, pem = folder / "smtp.crt", folder / "smtp.key"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    return crt, pem


class FakeSmtp:
    def __init__(self, folder: Path, *, user: str = "avisos@x.es", password: str = "S3cr3t-Valor!",  # noqa: S107 — servidor de prueba
                 offer_starttls: bool = True) -> None:
        self.cert, key = make_cert(folder)
        self.tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.tls.load_cert_chain(self.cert, key)
        self.user, self.password, self.offer_starttls = user, password, offer_starttls
        self._client_ctx = ssl.create_default_context(cafile=str(self.cert))
        self.messages: list[dict[str, object]] = []
        self.transcript: list[str] = []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def send(self, line: str) -> None:
                self.wfile.write(line.encode() + b"\r\n")
                self.wfile.flush()

            def handle(self) -> None:  # noqa: C901 — protocolo lineal
                secure, authed = False, False
                mail: dict[str, object] = {"rcpt": []}
                self.send("220 localhost ESMTP prueba")
                while True:
                    raw = self.rfile.readline()
                    if not raw:
                        return
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    outer.transcript.append(line)
                    cmd = line.split(" ", 1)[0].upper()
                    if cmd in ("EHLO", "HELO"):
                        ext = ["250-localhost"]
                        if outer.offer_starttls and not secure:
                            ext.append("250-STARTTLS")
                        ext.append("250 AUTH PLAIN")
                        for e in ext:
                            self.send(e)
                    elif cmd == "STARTTLS":
                        self.send("220 listo")
                        self.request = outer.tls.wrap_socket(self.request, server_side=True)
                        self.rfile = self.request.makefile("rb")
                        self.wfile = self.request.makefile("wb")
                        secure = True
                    elif cmd == "AUTH":
                        parts = line.split(" ")
                        _, u, p = base64.b64decode(parts[2]).decode().split("\0")
                        if secure and u == outer.user and p == outer.password:
                            authed = True
                            self.send("235 ok")
                        else:
                            self.send("535 credenciales")
                    elif cmd == "MAIL":
                        if not authed:
                            self.send("530 autenticación requerida")
                            continue
                        mail = {"from": line, "rcpt": []}
                        self.send("250 ok")
                    elif cmd == "RCPT":
                        if "rechazado" in line:
                            self.send("550 no existe")
                        else:
                            mail["rcpt"].append(line.split(":", 1)[1].strip(" <>"))  # type: ignore[union-attr]
                            self.send("250 ok")
                    elif cmd == "DATA":
                        self.send("354 adelante")
                        data = bytearray()
                        while (chunk := self.rfile.readline()) not in (b".\r\n", b""):
                            data += chunk
                        mail["data"] = bytes(data)
                        outer.messages.append(mail)
                        self.send("250 aceptado")
                    elif cmd == "QUIT":
                        self.send("221 adiós")
                        return
                    else:
                        self.send("502 no implementado")

        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def client_context(self) -> ssl.SSLContext:
        return self._client_ctx

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
