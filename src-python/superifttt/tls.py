"""Certificados TLS del SISTEMA en lugar del paquete certifi.

Muchas PYMES tienen un antivirus (ESET, Kaspersky, Avast…) o un proxy que inspecciona
HTTPS con su propia CA, instalada en el almacén de Windows. Con certifi, `requests`
fallaría con CERTIFICATE_VERIFY_FAILED en esos equipos aunque el navegador funcione.
truststore hace que ssl (y por tanto requests y smtplib) verifique contra el almacén
de Windows / Keychain de macOS / OpenSSL del sistema en Linux.
"""

from __future__ import annotations

import logging

_done = False


def use_system_trust_store() -> bool:
    global _done
    if _done:
        return True
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001 — sin truststore se sigue con certifi
        logging.getLogger("superifttt").warning("truststore no disponible: se usan los certificados de certifi")
        return False
    _done = True
    return True
