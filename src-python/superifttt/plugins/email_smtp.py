"""Enviar email por SMTP. TLS obligatorio (STARTTLS en 587 o SSL directo en 465).

Decisiones:
- Sin modo «sin cifrar»: la contraseña nunca viaja en claro.
- Certificados verificados con el almacén de Windows (truststore, ver orchestrator):
  funciona con antivirus/proxys corporativos que inspeccionan TLS con su propia CA.
- La contraseña llega en ctx.secrets["password"] (campo x-secret). Nunca se activa
  smtplib.set_debuglevel: el AUTH en base64 acabaría en los logs.
- SUPUESTO S-18: Microsoft 365 y Gmail exigen OAuth2 o «contraseña de aplicación».
  v1 soporta contraseña de aplicación; OAuth2 queda para v2.
"""

from __future__ import annotations

import mimetypes
import smtplib
import ssl
from collections.abc import Mapping
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result
from superifttt.plugins._common import UnsafePath, check_path, split_addresses, split_lines

MAX_ATTACH_BYTES = 20 * 1024 * 1024  # límite habitual de Exchange/Gmail (25 MB con base64)
MAX_RECIPIENTS = 100


def _valid_address(addr: str) -> bool:
    try:
        Address(addr_spec=addr)
    except (ValueError, IndexError):
        return False
    return "@" in addr


class EmailSmtpPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="email_smtp",
        version="1.0.0",
        name={"es": "Enviar email", "en": "Send email"},
        description={"es": "Envía un correo por SMTP con TLS, con adjuntos opcionales.",
                     "en": "Sends an email over SMTP with TLS."},
        permissions=frozenset({Permission.NET_SMTP, Permission.FS_READ}),
        default_timeout_s=60,
        max_timeout_s=300,
        params_schema={
            "type": "object",
            "required": ["host", "from_addr", "to", "subject"],
            "additionalProperties": False,
            "properties": {
                "host": {"type": "string", "title": "Servidor SMTP", "minLength": 3, "maxLength": 253,
                         "pattern": "^[A-Za-z0-9.-]+$", "x-no-template": True},
                "port": {"type": "integer", "title": "Puerto", "minimum": 1, "maximum": 65535, "default": 587},
                "security": {"enum": ["starttls", "ssl"], "title": "Cifrado", "default": "starttls",
                             "x-enum-labels": {"starttls": "STARTTLS (puerto 587)", "ssl": "SSL/TLS (puerto 465)"}},
                "username": {"type": "string", "title": "Usuario", "maxLength": 254},
                "password": {"type": "string", "x-secret": True, "title": "Contraseña (secreto)"},
                "from_addr": {"type": "string", "title": "Remitente (email)", "maxLength": 254},
                "from_name": {"type": "string", "title": "Nombre del remitente", "maxLength": 120},
                "to": {"type": "string", "title": "Para (separa con ; o ,)", "minLength": 3, "maxLength": 8000},
                "cc": {"type": "string", "title": "CC", "maxLength": 8000},
                "bcc": {"type": "string", "title": "CCO", "maxLength": 8000},
                "reply_to": {"type": "string", "title": "Responder a", "maxLength": 254},
                "subject": {"type": "string", "title": "Asunto", "maxLength": 998},
                "body": {"type": "string", "title": "Mensaje", "maxLength": 1048576, "x-multiline": True},
                "html": {"type": "boolean", "title": "El mensaje es HTML", "default": False},
                "attachments": {"type": "string", "title": "Adjuntos (una ruta por línea)", "maxLength": 40000,
                                "x-multiline": True},
            },
        },
        output_schema={"type": "object", "properties": {
            "message_id": {"type": "string"}, "recipients": {"type": "integer"},
            "refused": {"type": "array"}}},
    )

    # ------------------------------------------------------------ construcción
    def build_message(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> tuple[EmailMessage, list[str]]:
        to, cc, bcc = (split_addresses(params.get(k)) for k in ("to", "cc", "bcc"))
        everyone = to + cc + bcc
        bad = [a for a in [params["from_addr"], *everyone] if not _valid_address(a)]
        if bad:
            raise ValueError(f"direcciones no válidas: {', '.join(bad[:5])}")
        if not to:
            raise ValueError("falta al menos un destinatario en «Para»")
        if len(everyone) > MAX_RECIPIENTS:
            raise ValueError(f"más de {MAX_RECIPIENTS} destinatarios")

        msg = EmailMessage()
        msg["From"] = formataddr((params.get("from_name") or "", params["from_addr"]))
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        if params.get("reply_to"):
            msg["Reply-To"] = params["reply_to"]
        # Cabeceras con saltos de línea = inyección de cabeceras: se aplanan.
        msg["Subject"] = " ".join(str(params["subject"]).splitlines())
        msg["Date"] = formatdate(localtime=True)
        domain = params["from_addr"].rsplit("@", 1)[-1]
        msg["Message-ID"] = make_msgid(domain=domain)
        body = params.get("body") or ""
        if params.get("html"):
            msg.set_content("Este mensaje necesita un lector de correo con HTML.")
            msg.add_alternative(body, subtype="html")
        else:
            msg.set_content(body)

        total = 0
        for raw in split_lines(params.get("attachments")):
            path = check_path(ctx, raw, write=False, field="attachments")
            if not path.is_file():
                raise FileNotFoundError(str(path))
            total += path.stat().st_size
            if total > MAX_ATTACH_BYTES:
                raise ValueError("los adjuntos superan 20 MB")
            ctype, _ = mimetypes.guess_type(path.name)
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            msg.add_attachment(Path(path).read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
        return msg, everyone

    # ------------------------------------------------------------ conexión
    def _connect(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> smtplib.SMTP:
        host, port = params["host"], int(params.get("port") or 587)
        timeout = max(5.0, min(60.0, ctx.remaining_s()))
        tls = ssl.create_default_context()  # verifica certificado y nombre de host
        if params.get("security", "starttls") == "ssl":
            smtp: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout, context=tls)
        else:
            smtp = smtplib.SMTP(host, port, timeout=timeout)
            smtp.ehlo()
            if not smtp.has_extn("starttls"):
                smtp.quit()
                raise ssl.SSLError("el servidor no ofrece STARTTLS (TLS obligatorio)")
            smtp.starttls(context=tls)
            smtp.ehlo()
        password = ctx.secrets.get("password")
        if params.get("username") and password:
            smtp.login(params["username"], password)
        return smtp

    def _run(self, ctx: ExecutionContext, params: Mapping[str, Any], *, send: bool) -> Result:
        ctx.require(Permission.NET_SMTP)
        try:
            msg, rcpts = self.build_message(ctx, params) if send else (None, [])
            if msg is not None and split_lines(params.get("attachments")):
                ctx.require(Permission.FS_READ)
            ctx.check_cancelled()
            with self._connect(ctx, params) as smtp:
                if msg is None:
                    return Result.success({"tested": True})
                refused = smtp.send_message(msg, to_addrs=rcpts)
        except UnsafePath as e:
            return Result.failure(str(e), code="SMTP_ATTACH_PATH")
        except FileNotFoundError as e:
            return Result.failure(f"adjunto no encontrado: {e}", code="SMTP_ATTACH_MISSING")
        # SSLCertVerificationError hereda también de ValueError: va ANTES.
        except ssl.SSLCertVerificationError as e:
            return Result.failure(f"certificado del servidor no válido: {e.verify_message}", code="SMTP_TLS")
        except ssl.SSLError as e:
            return Result.failure(f"TLS: {e}", code="SMTP_TLS")
        except ValueError as e:
            return Result.failure(str(e), code="SMTP_INVALID")
        except smtplib.SMTPAuthenticationError as e:
            return Result.failure(f"usuario o contraseña rechazados ({e.smtp_code})", code="SMTP_AUTH")
        except smtplib.SMTPRecipientsRefused as e:
            return Result.failure(f"destinatarios rechazados: {', '.join(e.recipients)}", code="SMTP_REFUSED")
        except smtplib.SMTPSenderRefused as e:
            return Result.failure(f"remitente rechazado ({e.smtp_code})", code="SMTP_REFUSED")
        except smtplib.SMTPResponseException as e:
            # 4xx = temporal (greylisting, cuota): reintentar. 5xx = definitivo.
            return Result.failure(f"SMTP {e.smtp_code}", code="SMTP_ERROR", retryable=400 <= e.smtp_code < 500)
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError, OSError) as e:
            return Result.failure(f"conexión: {type(e).__name__}", code="SMTP_NETWORK", retryable=True)
        ok = len(rcpts) - len(refused)
        if ok == 0:
            return Result.failure("ningún destinatario aceptado", code="SMTP_REFUSED")
        return Result.success({"message_id": msg["Message-ID"], "recipients": ok, "refused": sorted(refused)})

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        return self._run(ctx, params, send=True)

    def test(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        """«Probar»: conecta, negocia TLS e inicia sesión. No envía nada."""
        return self._run(ctx, params, send=False)
