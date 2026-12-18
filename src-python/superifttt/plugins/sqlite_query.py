"""Consulta a una base SQLite del cliente (p. ej. la de su programa de facturación).

Decisiones:
- Modo «read» por defecto: se abre con `?mode=ro` + PRAGMA query_only. Escribir
  exige elegir «write» explícitamente (y el permiso fs.write).
- Una sola sentencia por paso (sqlite3 rechaza varias) y parámetros `?` en lugar
  de concatenar texto: las plantillas {{…}} van en «Parámetros», no en el SQL.
- ATTACH/DETACH prohibidos por authorizer: la consulta no puede abrir otros archivos.
- Nunca la base de datos de Super IFTTT (check_path bloquea la carpeta de datos).
- Base bloqueada por el otro programa → error reintentable SQLITE_BUSY.
- Cancelación y tiempo límite con progress handler (interrumpe consultas largas).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from superifttt.plugin_base import ActionPlugin, ExecutionContext, Permission, PluginManifest, Result
from superifttt.plugins._common import UnsafePath, check_path

SQLITE_DENY = 1
_DENIED_ACTIONS = {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH}
MAX_CELL_TEXT = 4096


def _cell(v: Any) -> Any:
    if isinstance(v, bytes):
        return f"<{len(v)} bytes>"
    if isinstance(v, str) and len(v) > MAX_CELL_TEXT:
        return v[:MAX_CELL_TEXT] + "…"
    return v


class SqliteQueryPlugin(ActionPlugin):
    manifest = PluginManifest(
        id="sqlite_query",
        version="1.0.0",
        name={"es": "Consulta SQLite", "en": "SQLite query"},
        description={"es": "Lee o actualiza una base de datos SQLite (.db, .sqlite).",
                     "en": "Reads or updates an SQLite database."},
        permissions=frozenset({Permission.DB_SQLITE, Permission.FS_READ, Permission.FS_WRITE}),
        default_timeout_s=60,
        max_timeout_s=600,
        params_schema={
            "type": "object",
            "required": ["db_path", "sql"],
            "additionalProperties": False,
            "properties": {
                "db_path": {"type": "string", "title": "Base de datos", "minLength": 3, "maxLength": 4096,
                            "x-widget": "file"},
                "sql": {"type": "string", "title": "SQL (una sentencia, usa ? para los valores)", "minLength": 6,
                        "maxLength": 100000, "x-multiline": True, "x-no-template": True},
                "parameters": {"type": "array", "title": "Parámetros (lista JSON)", "maxItems": 100,
                               "items": {"type": ["string", "number", "integer", "boolean", "null"]}},
                "mode": {"enum": ["read", "write"], "title": "Modo", "default": "read",
                         "x-enum-labels": {"read": "Solo lectura", "write": "Lectura y escritura"}},
                "max_rows": {"type": "integer", "title": "Máximo de filas", "minimum": 1, "maximum": 10000,
                             "default": 500},
            },
        },
        output_schema={"type": "object", "properties": {
            "rows": {"type": "array"}, "columns": {"type": "array"}, "row_count": {"type": "integer"},
            "first": {"type": "object"}, "rows_affected": {"type": "integer"}, "last_row_id": {}}},
    )

    def execute(self, ctx: ExecutionContext, params: Mapping[str, Any]) -> Result:
        write = params.get("mode", "read") == "write"
        ctx.require(Permission.DB_SQLITE, Permission.FS_READ)
        if write:
            ctx.require(Permission.FS_WRITE)
        try:
            path = check_path(ctx, params["db_path"], write=write, field="db_path")
        except UnsafePath as e:
            return Result.failure(str(e), code="SQLITE_PATH")
        if not path.is_file():
            return Result.failure(f"la base de datos no existe: {path}", code="SQLITE_NOT_FOUND")

        uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=min(10.0, max(1.0, ctx.remaining_s())),
                                   isolation_level=None, check_same_thread=True)
        except sqlite3.Error as e:
            return Result.failure(f"no se pudo abrir: {e}", code="SQLITE_OPEN")
        try:
            conn.set_authorizer(lambda action, *_: SQLITE_DENY if action in _DENIED_ACTIONS else 0)
            conn.set_progress_handler(lambda: 1 if (ctx.cancel_event.is_set() or ctx.remaining_s() <= 0) else 0,
                                      10_000)
            if not write:
                conn.execute("PRAGMA query_only = 1")
            return self._run(conn, params, write)
        except sqlite3.OperationalError as e:
            msg = str(e)
            if "locked" in msg or "busy" in msg:
                return Result.failure("la base de datos está bloqueada por otro programa", code="SQLITE_BUSY",
                                      retryable=True)
            if "interrupted" in msg:
                return Result.failure("consulta cancelada o tiempo agotado", code="SQLITE_TIMEOUT")
            if "readonly" in msg or "read-only" in msg or "query_only" in msg:
                return Result.failure("modo lectura: cambia «Modo» a write para modificar datos",
                                      code="SQLITE_READONLY")
            return Result.failure(f"SQL: {msg}", code="SQLITE_SQL")
        except sqlite3.DatabaseError as e:
            if "not authorized" in str(e):
                return Result.failure("ATTACH/DETACH no permitidos", code="SQLITE_DENIED")
            return Result.failure(f"SQL: {e}", code="SQLITE_SQL")
        except (sqlite3.ProgrammingError, sqlite3.Warning) as e:
            # «You can only execute one statement at a time», nº de parámetros incorrecto…
            return Result.failure(f"SQL: {e}", code="SQLITE_SQL")
        finally:
            conn.close()

    @staticmethod
    def _run(conn: sqlite3.Connection, params: Mapping[str, Any], write: bool) -> Result:
        args = list(params.get("parameters") or [])
        if write:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(params["sql"], args)
                rows = cur.fetchmany(int(params.get("max_rows", 500))) if cur.description else []
                cols = [d[0] for d in cur.description or []]
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            affected, last_id = cur.rowcount, cur.lastrowid
        else:
            cur = conn.execute(params["sql"], args)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(int(params.get("max_rows", 500))) if cur.description else []
            affected, last_id = 0, None
        data = [{c: _cell(v) for c, v in zip(cols, r, strict=True)} for r in rows]
        return Result.success({"columns": cols, "rows": data, "row_count": len(data),
                               "first": data[0] if data else {}, "rows_affected": max(affected, 0),
                               "last_row_id": last_id})
