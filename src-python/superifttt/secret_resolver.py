"""Resolución de secretos. SQLite/YAML solo guardan `secret://tipo/nombre`.

Flujo (centralizado, decisión cerrada):
    RuleEngine._resolve_secrets()
        → SecretResolver.get(ref)
        → valor registrado en el Redactor
        → ctx.secrets[campo] = valor; el campo se ELIMINA de params
El plugin nunca ve la referencia; los logs nunca ven el valor.
"""

from __future__ import annotations

import os
import re
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass

SECRET_REF_RE = re.compile(r"^secret://(?P<kind>[a-z0-9_-]{1,32})/(?P<name>[a-z0-9_.-]{1,64})$")
KEYRING_SERVICE = "SuperIFTTT"


def is_secret_ref(value: object) -> bool:
    return isinstance(value, str) and value.startswith("secret://")


@dataclass(frozen=True)
class SecretRef:
    kind: str
    name: str

    @classmethod
    def parse(cls, raw: str) -> SecretRef:
        m = SECRET_REF_RE.match(raw)
        if not m:
            raise ValueError(f"referencia de secreto inválida: {raw!r}")
        return cls(kind=m["kind"], name=m["name"])

    def __str__(self) -> str:
        return f"secret://{self.kind}/{self.name}"


class SecretNotFound(KeyError):
    pass


class SecretBackendUnavailable(RuntimeError):
    pass


class SecretResolver(ABC):
    backend_id: str

    @abstractmethod
    def get(self, ref: SecretRef) -> str: ...

    @abstractmethod
    def set(self, ref: SecretRef, value: str) -> None: ...

    @abstractmethod
    def delete(self, ref: SecretRef) -> None: ...

    def exists(self, ref: SecretRef) -> bool:
        try:
            self.get(ref)
            return True
        except SecretNotFound:
            return False


class WindowsCredentialResolver(SecretResolver):
    """Windows Credential Manager vía keyring.

    Se instancia el backend WinVaultKeyring DIRECTAMENTE: el descubrimiento
    automático de keyring usa entry points de importlib.metadata, que no
    existen en un binario de Nuitka.
    """

    backend_id = "wincred"

    def __init__(self) -> None:
        from keyring.backends.Windows import WinVaultKeyring

        self._kr = WinVaultKeyring()

    def get(self, ref: SecretRef) -> str:
        value = self._kr.get_password(KEYRING_SERVICE, str(ref))
        if value is None:
            raise SecretNotFound(str(ref))
        return value

    def set(self, ref: SecretRef, value: str) -> None:
        self._kr.set_password(KEYRING_SERVICE, str(ref), value)

    def delete(self, ref: SecretRef) -> None:
        from keyring.errors import PasswordDeleteError

        try:
            self._kr.delete_password(KEYRING_SERVICE, str(ref))
        except PasswordDeleteError as e:
            raise SecretNotFound(str(ref)) from e


class MacOSKeychainResolver(SecretResolver):
    """Stub. Futuro: keyring.backends.macOS.Keyring."""

    backend_id = "keychain"

    def get(self, ref: SecretRef) -> str:
        raise SecretBackendUnavailable("macOS Keychain no implementado aún")

    def set(self, ref: SecretRef, value: str) -> None:
        raise SecretBackendUnavailable("macOS Keychain no implementado aún")

    def delete(self, ref: SecretRef) -> None:
        raise SecretBackendUnavailable("macOS Keychain no implementado aún")


class LinuxSecretServiceResolver(SecretResolver):
    """Stub. Futuro: keyring.backends.SecretService.Keyring (libsecret)."""

    backend_id = "secretservice"

    def get(self, ref: SecretRef) -> str:
        raise SecretBackendUnavailable("Secret Service no implementado aún")

    def set(self, ref: SecretRef, value: str) -> None:
        raise SecretBackendUnavailable("Secret Service no implementado aún")

    def delete(self, ref: SecretRef) -> None:
        raise SecretBackendUnavailable("Secret Service no implementado aún")


class InMemoryResolver(SecretResolver):
    """Solo tests y desarrollo (SUPERIFTTT_SECRETS=memory)."""

    backend_id = "memory"

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get(self, ref: SecretRef) -> str:
        try:
            return self._data[str(ref)]
        except KeyError as e:
            raise SecretNotFound(str(ref)) from e

    def set(self, ref: SecretRef, value: str) -> None:
        self._data[str(ref)] = value

    def delete(self, ref: SecretRef) -> None:
        if self._data.pop(str(ref), None) is None:
            raise SecretNotFound(str(ref))


def get_secret_resolver() -> SecretResolver:
    # Solo desde el código fuente: el ejecutable entregado siempre usa el almacén del sistema.
    if os.environ.get("SUPERIFTTT_SECRETS") == "memory" and "__compiled__" not in globals():
        return InMemoryResolver()
    if sys.platform == "win32":
        return WindowsCredentialResolver()
    if sys.platform == "darwin":
        return MacOSKeychainResolver()
    return LinuxSecretServiceResolver()
