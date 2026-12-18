"""Acceso a SQLite.

Decisiones:
  - Una conexión principal usada SOLO desde el hilo del event loop.
  - El bombeo de logs (hilo propio) abre SU conexión (WAL permite lector/escritor concurrentes).
  - Autocommit (isolation_level=None) + transacciones explícitas con tx().
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from superifttt.db.migrations import MIGRATIONS

MAX_OUTPUT_BYTES = 64 * 1024


def now_ms() -> int:
    return int(time.time() * 1000)


class MigrationError(RuntimeError):
    pass


class ConflictError(RuntimeError):
    pass


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.conn = connect(path)
        self.settings = SettingsRepo(self.conn)
        self.rules = RulesRepo(self.conn)
        self.executions = ExecutionsRepo(self.conn)
        self.steps = StepsRepo(self.conn)
        self.usage = UsageRepo(self.conn)
        self.plugins = PluginsRepo(self.conn)
        self.secret_refs = SecretRefsRepo(self.conn)
        self.logs = LogsRepo(self.conn)

    def migrate(self) -> int:
        current = self.conn.execute("PRAGMA user_version").fetchone()[0]
        latest = MIGRATIONS[-1].VERSION
        if current > latest:
            raise MigrationError(f"base de datos v{current} más nueva que el motor (v{latest})")
        for m in MIGRATIONS:
            checksum = hashlib.sha256(m.SQL.encode()).hexdigest()
            if m.VERSION <= current:
                row = self.conn.execute(
                    "SELECT checksum FROM schema_migrations WHERE version = ?", (m.VERSION,)
                ).fetchone()
                if row and row[0] != checksum:
                    raise MigrationError(f"la migración {m.VERSION} fue modificada tras publicarse")
                continue
            # executescript hace COMMIT implícito previo; la migración entera va en su transacción.
            self.conn.executescript(
                "BEGIN IMMEDIATE;\n" + m.SQL + "\n"
                f"INSERT INTO schema_migrations (version, name, checksum, applied_at) "
                f"VALUES ({m.VERSION}, '{m.NAME}', '{checksum}', {now_ms()});\n"
                f"PRAGMA user_version = {m.VERSION};\nCOMMIT;"
            )
        return latest

    def close(self) -> None:
        self.conn.close()


# ─────────────────────────────── repos ───────────────────────────────


class SettingsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def get(self, key: str, default: Any = None) -> Any:
        row = self._c.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set(self, key: str, value: Any) -> None:
        self._c.execute(
            "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
            (key, _dumps(value), now_ms()),
        )

    def delete(self, key: str) -> None:
        self._c.execute("DELETE FROM settings WHERE key = ?", (key,))

    def public(self) -> dict[str, Any]:
        """Ajustes visibles para la UI: nunca license_* ni trial_*."""
        rows = self._c.execute(
            "SELECT key, value_json FROM settings WHERE key NOT LIKE 'license\\_%' ESCAPE '\\' "
            "AND key NOT LIKE 'trial\\_%' ESCAPE '\\'"
        ).fetchall()
        return {r["key"]: json.loads(r["value_json"]) for r in rows}


def _rule_row(r: sqlite3.Row, *, with_definition: bool = True) -> dict[str, Any]:
    d = {k: r[k] for k in r.keys() if k != "definition_json"}
    d["enabled"] = bool(d["enabled"])
    if with_definition:
        d["definition"] = json.loads(r["definition_json"])
    return d


class RulesRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def list(self) -> list[dict[str, Any]]:
        rows = self._c.execute(
            "SELECT * FROM rules WHERE deleted_at IS NULL ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [_rule_row(r, with_definition=False) for r in rows]

    def get(self, rule_id: str) -> dict[str, Any] | None:
        r = self._c.execute("SELECT * FROM rules WHERE id = ? AND deleted_at IS NULL", (rule_id,)).fetchone()
        return None if r is None else _rule_row(r)

    def list_enabled(self) -> list[dict[str, Any]]:
        rows = self._c.execute("SELECT * FROM rules WHERE enabled = 1 AND deleted_at IS NULL").fetchall()
        return [_rule_row(r) for r in rows]

    def count_active(self) -> int:
        return self._c.execute("SELECT count(*) FROM rules WHERE deleted_at IS NULL").fetchone()[0]

    def distinct_plugins(self, extra_rule: Mapping[str, Any] | None = None,
                         exclude_id: str | None = None) -> set[str]:
        rows = self._c.execute(
            "SELECT DISTINCT json_extract(a.value, '$.plugin') "
            "FROM rules, json_each(rules.definition_json, '$.actions') a "
            "WHERE rules.deleted_at IS NULL AND rules.enabled = 1 AND rules.id IS NOT ?",
            (exclude_id,),
        ).fetchall()
        plugins = {r[0] for r in rows}
        if extra_rule:
            plugins |= {a["plugin"] for a in extra_rule["actions"]}
        return plugins

    def save(self, *, rule_id: str | None, name: str, description: str, definition: Mapping[str, Any],
             expected_revision: int | None, secret_refs: set[str]) -> dict[str, Any]:
        ts = now_ms()
        with tx(self._c):
            if rule_id is None:
                rule_id = str(uuid.uuid4())
                self._c.execute(
                    "INSERT INTO rules (id, name, description, enabled, trigger_type, definition_json, "
                    "created_at, updated_at) VALUES (?, ?, ?, 0, ?, ?, ?, ?)",
                    (rule_id, name, description, definition["trigger"]["type"], _dumps(definition), ts, ts),
                )
            else:
                cur = self._c.execute(
                    "UPDATE rules SET name = ?, description = ?, trigger_type = ?, definition_json = ?, "
                    "revision = revision + 1, updated_at = ? "
                    "WHERE id = ? AND deleted_at IS NULL AND (? IS NULL OR revision = ?)",
                    (name, description, definition["trigger"]["type"], _dumps(definition), ts,
                     rule_id, expected_revision, expected_revision),
                )
                if cur.rowcount == 0:
                    raise ConflictError("la regla cambió en otra ventana o no existe")
            self._c.execute("DELETE FROM rule_secret_usage WHERE rule_id = ?", (rule_id,))
            self._c.executemany("INSERT INTO rule_secret_usage (rule_id, ref) VALUES (?, ?)",
                                [(rule_id, r) for r in sorted(secret_refs)])
        rec = self.get(rule_id)
        if rec is None:  # imposible salvo corrupción: la acabamos de escribir
            raise ConflictError("la regla desapareció tras guardarla")
        return rec

    def soft_delete(self, rule_id: str) -> bool:
        with tx(self._c):
            cur = self._c.execute("UPDATE rules SET deleted_at = ?, enabled = 0 WHERE id = ? AND deleted_at IS NULL",
                                  (now_ms(), rule_id))
            self._c.execute("DELETE FROM rule_secret_usage WHERE rule_id = ?", (rule_id,))
        return cur.rowcount == 1

    def set_enabled(self, rule_id: str, enabled: bool) -> bool:
        cur = self._c.execute("UPDATE rules SET enabled = ?, updated_at = ? WHERE id = ? AND deleted_at IS NULL",
                              (int(enabled), now_ms(), rule_id))
        return cur.rowcount == 1

    def touch_last_run(self, rule_id: str, status: str) -> None:
        self._c.execute("UPDATE rules SET last_run_at = ?, last_status = ? WHERE id = ?",
                        (now_ms(), status, rule_id))


class ExecutionsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def create(self, rule_id: str, revision: int, trigger_type: str, payload: Mapping[str, Any]) -> int:
        cur = self._c.execute(
            "INSERT INTO executions (rule_id, rule_revision, trigger_type, trigger_payload_json, status, queued_at) "
            "VALUES (?, ?, ?, ?, 'queued', ?)",
            (rule_id, revision, trigger_type, _dumps(payload), now_ms()),
        )
        return int(cur.lastrowid or 0)

    def mark_running(self, exec_id: int) -> None:
        self._c.execute("UPDATE executions SET status = 'running', started_at = ? WHERE id = ?", (now_ms(), exec_id))

    def finish(self, exec_id: int, status: str, *, skip_reason: str | None = None,
               error_code: str | None = None, error_message: str | None = None) -> None:
        ts = now_ms()
        self._c.execute(
            "UPDATE executions SET status = ?, skip_reason = ?, error_code = ?, error_message = ?, "
            "started_at = coalesce(started_at, ?), finished_at = ? WHERE id = ?",
            (status, skip_reason, error_code, error_message, ts, ts, exec_id),
        )

    def purge_older_than(self, cutoff_ms: int) -> int:
        """Retención: borra ejecuciones TERMINADAS antes de cutoff (los pasos caen por ON DELETE CASCADE)."""
        return self._c.execute(
            "DELETE FROM executions WHERE finished_at IS NOT NULL AND finished_at < ? "
            "AND status NOT IN ('queued', 'running')", (cutoff_ms,)).rowcount

    def recover_orphans(self) -> int:
        """Al arrancar: lo que quedó 'queued'/'running' por un cierre abrupto."""
        ts = now_ms()
        cur = self._c.execute(
            "UPDATE executions SET status = 'cancelled', error_code = 'ENGINE_RESTART', "
            "finished_at = ? WHERE status IN ('queued', 'running')", (ts,))
        return cur.rowcount

    def list(self, *, rule_id: str | None, status: str | None, before_id: int | None,
             limit: int) -> list[dict[str, Any]]:
        rows = self._c.execute(
            "SELECT e.*, r.name AS rule_name FROM executions e JOIN rules r ON r.id = e.rule_id "
            "WHERE (? IS NULL OR e.rule_id = ?) AND (? IS NULL OR e.status = ?) AND (? IS NULL OR e.id < ?) "
            "ORDER BY e.id DESC LIMIT ?",
            (rule_id, rule_id, status, status, before_id, before_id, limit),
        ).fetchall()
        return [_exec_row(r) for r in rows]

    def get(self, exec_id: int) -> dict[str, Any] | None:
        r = self._c.execute("SELECT * FROM executions WHERE id = ?", (exec_id,)).fetchone()
        if r is None:
            return None
        d = _exec_row(r)
        d["steps"] = [
            {**{k: s[k] for k in s.keys() if k != "output_json"},
             "output": json.loads(s["output_json"]) if s["output_json"] else None}
            for s in self._c.execute(
                "SELECT * FROM execution_steps WHERE execution_id = ? ORDER BY step_index, attempt", (exec_id,))
        ]
        return d


def _exec_row(r: sqlite3.Row) -> dict[str, Any]:
    d = {k: r[k] for k in r.keys() if k != "trigger_payload_json"}
    d["trigger_payload"] = json.loads(r["trigger_payload_json"])
    return d


class StepsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def start(self, exec_id: int, key: str, idx: int, plugin_id: str, attempt: int) -> int:
        cur = self._c.execute(
            "INSERT INTO execution_steps (execution_id, step_key, step_index, plugin_id, attempt, status, started_at) "
            "VALUES (?, ?, ?, ?, ?, 'running', ?)", (exec_id, key, idx, plugin_id, attempt, now_ms()))
        return int(cur.lastrowid or 0)

    def finish(self, step_id: int, status: str, output: Mapping[str, Any] | None,
               error_code: str | None, error_message: str | None) -> None:
        out = None if output is None else _dumps(output)
        if out is not None and len(out.encode()) > MAX_OUTPUT_BYTES:
            out = _dumps({"_truncated": True, "_bytes": len(out.encode())})
        self._c.execute(
            "UPDATE execution_steps SET status = ?, output_json = ?, error_code = ?, error_message = ?, "
            "finished_at = ? WHERE id = ?", (status, out, error_code, error_message, now_ms(), step_id))


class UsageRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def get_today(self) -> int:
        row = self._c.execute("SELECT executions FROM usage_daily WHERE day = ?",
                              (date.today().isoformat(),)).fetchone()
        return 0 if row is None else int(row[0])

    def increment_today(self) -> None:
        self._c.execute(
            "INSERT INTO usage_daily (day, executions) VALUES (?, 1) "
            "ON CONFLICT (day) DO UPDATE SET executions = executions + 1", (date.today().isoformat(),))


class PluginsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def sync_builtin(self, manifests: list[dict[str, Any]]) -> None:
        ts = now_ms()
        with tx(self._c):
            for m in manifests:
                self._c.execute(
                    "INSERT INTO plugins_registry (id, version, api_version, source, manifest_json, "
                    "permissions_granted_json, installed_at, updated_at) VALUES (?, ?, ?, 'builtin', ?, ?, ?, ?) "
                    "ON CONFLICT (id) DO UPDATE SET version = excluded.version, api_version = excluded.api_version, "
                    "manifest_json = excluded.manifest_json, "
                    "permissions_granted_json = excluded.permissions_granted_json, updated_at = excluded.updated_at",
                    (m["id"], m["version"], m["api_version"], _dumps(m), _dumps(m["permissions"]), ts, ts),
                )

    def list(self) -> list[dict[str, Any]]:
        rows = self._c.execute("SELECT * FROM plugins_registry ORDER BY id").fetchall()
        return [{"id": r["id"], "version": r["version"], "source": r["source"], "enabled": bool(r["enabled"]),
                 "manifest": json.loads(r["manifest_json"])} for r in rows]


class SecretRefsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def list(self) -> list[dict[str, Any]]:
        rows = self._c.execute(
            "SELECT s.*, (SELECT count(*) FROM rule_secret_usage u WHERE u.ref = s.ref) AS used_by "
            "FROM secrets_refs s ORDER BY s.ref").fetchall()
        return [dict(r) for r in rows]

    def exists(self, ref: str) -> bool:
        return self._c.execute("SELECT 1 FROM secrets_refs WHERE ref = ?", (ref,)).fetchone() is not None

    def upsert(self, ref: str, kind: str, label: str, backend: str) -> None:
        ts = now_ms()
        self._c.execute(
            "INSERT INTO secrets_refs (ref, kind, label, backend, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (ref) DO UPDATE SET kind = excluded.kind, label = excluded.label, "
            "backend = excluded.backend, updated_at = excluded.updated_at",
            (ref, kind, label, backend, ts, ts))

    def used_by(self, ref: str) -> list[str]:
        return [r[0] for r in self._c.execute("SELECT rule_id FROM rule_secret_usage WHERE ref = ?", (ref,))]

    def delete(self, ref: str) -> None:
        self._c.execute("DELETE FROM secrets_refs WHERE ref = ?", (ref,))

    def touch(self, ref: str) -> None:
        self._c.execute("UPDATE secrets_refs SET last_used_at = ? WHERE ref = ?", (now_ms(), ref))


LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}


class LogsRepo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._c = conn

    def query(self, *, since_ms: int | None, until_ms: int | None, min_level: str | None,
              rule_id: str | None, execution_id: int | None, text: str | None, limit: int) -> list[dict[str, Any]]:
        like = None if not text else "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self._c.execute(
            "SELECT id, ts, level, source, rule_id, execution_id, message, data_json FROM logs "
            "WHERE (? IS NULL OR ts >= ?) AND (? IS NULL OR ts <= ?) AND level >= ? "
            "AND (? IS NULL OR rule_id = ?) AND (? IS NULL OR execution_id = ?) "
            "AND (? IS NULL OR message LIKE ? ESCAPE '\\') ORDER BY ts DESC, id DESC LIMIT ?",
            (since_ms, since_ms, until_ms, until_ms, LEVELS.get(min_level or "debug", 10),
             rule_id, rule_id, execution_id, execution_id, like, like, limit),
        ).fetchall()
        return [{**{k: r[k] for k in r.keys() if k != "data_json"},
                 "data": json.loads(r["data_json"]) if r["data_json"] else None} for r in rows]

    def purge_older_than(self, cutoff_ms: int) -> int:
        return self._c.execute("DELETE FROM logs WHERE ts < ?", (cutoff_ms,)).rowcount


def insert_logs(conn: sqlite3.Connection, rows: list[tuple[Any, ...]]) -> None:
    """Usado por el hilo LogPump con su propia conexión."""
    with tx(conn):
        conn.executemany(
            "INSERT INTO logs (ts, level, source, rule_id, execution_id, message, data_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
