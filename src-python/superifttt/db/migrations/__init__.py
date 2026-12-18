"""Migraciones en orden. Añadir una nueva = nuevo módulo mNNNN_*.py + entrada aquí.
Nunca se edita una migración ya publicada (el checksum lo detecta)."""

from superifttt.db.migrations import m0001_init

MIGRATIONS = [m0001_init]
