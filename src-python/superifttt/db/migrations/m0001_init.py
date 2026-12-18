"""Migración 0001: esquema inicial.

Convenciones:
  - Todas las marcas de tiempo: INTEGER, milisegundos Unix UTC (*_at, ts).
  - JSON en columnas TEXT con CHECK (json_valid(...)).
  - Tablas STRICT (SQLite ≥ 3.37; CPython 3.12 en Windows trae ≥ 3.45).
  - Versión del esquema: PRAGMA user_version (fuente de verdad) +
    schema_migrations (auditoría, checksum del SQL aplicado).
  - El SQL vive en un módulo Python (no en .sql) para que Nuitka lo compile
    sin --include-data-files.
"""

VERSION = 1
NAME = "init"

SQL = r"""
-- ───────────────────────── versión / migraciones ─────────────────────────
CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    checksum    TEXT    NOT NULL,              -- sha256 del SQL aplicado
    applied_at  INTEGER NOT NULL
) STRICT;

-- ───────────────────────────────── reglas ─────────────────────────────────
CREATE TABLE rules (
    id                 TEXT    PRIMARY KEY CHECK (length(id) = 36),        -- UUIDv4
    name               TEXT    NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    description        TEXT    NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    enabled            INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    trigger_type       TEXT    NOT NULL CHECK (trigger_type IN
                         ('cron','interval','file_watch','hotkey','startup','manual')),
    definition_json    TEXT    NOT NULL CHECK (json_valid(definition_json)),  -- Cuándo→Si→Entonces
    definition_schema  INTEGER NOT NULL DEFAULT 1,
    revision           INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),     -- bloqueo optimista
    created_at         INTEGER NOT NULL,
    updated_at         INTEGER NOT NULL,
    last_run_at        INTEGER,
    last_status        TEXT,
    deleted_at         INTEGER                                               -- borrado lógico
) STRICT;

-- Nombre único (sin distinguir mayúsculas) entre reglas no borradas
CREATE UNIQUE INDEX ux_rules_name_active ON rules (name COLLATE NOCASE) WHERE deleted_at IS NULL;
-- Arranque del scheduler: reglas activas
CREATE INDEX ix_rules_enabled ON rules (enabled, trigger_type) WHERE deleted_at IS NULL;

-- ──────────────────────────── ejecuciones ────────────────────────────
CREATE TABLE executions (
    id                    INTEGER PRIMARY KEY,
    rule_id               TEXT    NOT NULL REFERENCES rules (id),
    rule_revision         INTEGER NOT NULL,
    trigger_type          TEXT    NOT NULL,
    trigger_payload_json  TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(trigger_payload_json)), -- redactado
    status                TEXT    NOT NULL CHECK (status IN
                            ('queued','running','success','failed','timeout','skipped','cancelled')),
    skip_reason           TEXT,     -- CONDITIONS_FALSE | ALREADY_RUNNING | LICENSE_* | PAUSED
    error_code            TEXT,
    error_message         TEXT,     -- redactado, ≤ 2000
    queued_at             INTEGER NOT NULL,
    started_at            INTEGER,
    finished_at           INTEGER,
    duration_ms           INTEGER GENERATED ALWAYS AS (finished_at - started_at) VIRTUAL
) STRICT;

-- Historial de una regla (paginado por id descendente)
CREATE INDEX ix_executions_rule ON executions (rule_id, id DESC);
-- Filtro por estado en la vista global
CREATE INDEX ix_executions_status ON executions (status, id DESC);
-- Purga por antigüedad y gráficas por fecha
CREATE INDEX ix_executions_queued_at ON executions (queued_at);
-- Recuperación al arrancar: ejecuciones huérfanas de un cierre abrupto
CREATE INDEX ix_executions_open ON executions (status) WHERE status IN ('queued', 'running');

CREATE TABLE execution_steps (
    id             INTEGER PRIMARY KEY,
    execution_id   INTEGER NOT NULL REFERENCES executions (id) ON DELETE CASCADE,
    step_key       TEXT    NOT NULL,            -- "a1" de la definición
    step_index     INTEGER NOT NULL,
    plugin_id      TEXT    NOT NULL,
    attempt        INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
    status         TEXT    NOT NULL CHECK (status IN ('running','success','failed','timeout','cancelled')),
    error_code     TEXT,
    error_message  TEXT,
    output_json    TEXT    CHECK (output_json IS NULL OR json_valid(output_json)),   -- redactado, ≤ 64 KB
    started_at     INTEGER NOT NULL,
    finished_at    INTEGER,
    UNIQUE (execution_id, step_index, attempt)
) STRICT;

-- ─────────────────────────────── logs ───────────────────────────────
-- Sin FK a propósito: los logs no bloquean escrituras ni dependen de purgas.
CREATE TABLE logs (
    id            INTEGER PRIMARY KEY,
    ts            INTEGER NOT NULL,
    level         INTEGER NOT NULL CHECK (level IN (10, 20, 30, 40, 50)),   -- niveles de logging
    source        TEXT    NOT NULL,           -- engine | scheduler | rpc | license | plugin:<id>
    rule_id       TEXT,
    execution_id  INTEGER,
    message       TEXT    NOT NULL,           -- redactado
    data_json     TEXT    CHECK (data_json IS NULL OR json_valid(data_json))
) STRICT;

CREATE INDEX ix_logs_ts           ON logs (ts);
CREATE INDEX ix_logs_level_ts     ON logs (level, ts);
CREATE INDEX ix_logs_rule_ts      ON logs (rule_id, ts) WHERE rule_id IS NOT NULL;
CREATE INDEX ix_logs_execution    ON logs (execution_id) WHERE execution_id IS NOT NULL;

-- ───────────────────────────── ajustes ─────────────────────────────
CREATE TABLE settings (
    key         TEXT    PRIMARY KEY CHECK (length(key) BETWEEN 1 AND 64 AND key NOT GLOB '*[^a-z0-9_]*'),
    value_json  TEXT    NOT NULL CHECK (json_valid(value_json)),
    updated_at  INTEGER NOT NULL
) STRICT;

-- ───────────────────────── registro de plugins ─────────────────────────
CREATE TABLE plugins_registry (
    id                        TEXT    PRIMARY KEY,              -- manifest.id
    version                   TEXT    NOT NULL,
    api_version               INTEGER NOT NULL,
    source                    TEXT    NOT NULL CHECK (source IN ('builtin', 'external')),
    enabled                   INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    manifest_json             TEXT    NOT NULL CHECK (json_valid(manifest_json)),
    permissions_granted_json  TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(permissions_granted_json)),
    package_sha256            TEXT,                             -- v2: hash del .zip
    signature_key_id          TEXT,                             -- v2: id de la clave Ed25519 firmante
    installed_at              INTEGER NOT NULL,
    updated_at                INTEGER NOT NULL,
    CHECK (source = 'builtin' OR (package_sha256 IS NOT NULL AND signature_key_id IS NOT NULL))
) STRICT;

-- ───────────────────── secretos: SOLO referencias ─────────────────────
-- No existe columna de valor, a propósito. El valor vive en el
-- Administrador de credenciales de Windows (keyring, servicio "SuperIFTTT").
CREATE TABLE secrets_refs (
    ref           TEXT    PRIMARY KEY CHECK (ref GLOB 'secret://?*/?*' AND length(ref) <= 110),
    kind          TEXT    NOT NULL CHECK (kind IN ('smtp', 'http', 'sqlite', 'generic')),
    label         TEXT    NOT NULL CHECK (length(label) BETWEEN 1 AND 80),
    backend       TEXT    NOT NULL CHECK (backend IN ('wincred', 'keychain', 'secretservice', 'memory')),
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    last_used_at  INTEGER
) STRICT;

-- Qué reglas usan qué secreto (avisar antes de borrar un secreto en uso)
CREATE TABLE rule_secret_usage (
    rule_id  TEXT NOT NULL REFERENCES rules (id) ON DELETE CASCADE,
    ref      TEXT NOT NULL REFERENCES secrets_refs (ref) ON DELETE RESTRICT,
    PRIMARY KEY (rule_id, ref)
) STRICT, WITHOUT ROWID;

CREATE INDEX ix_rule_secret_usage_ref ON rule_secret_usage (ref);

-- ─────────────────── contador diario (límite de licencia) ───────────────────
CREATE TABLE usage_daily (
    day         TEXT    PRIMARY KEY CHECK (day GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),  -- fecha local
    executions  INTEGER NOT NULL DEFAULT 0
) STRICT;

-- ───────────────────────────── semillas ─────────────────────────────
INSERT INTO settings (key, value_json, updated_at) VALUES
    ('ui_theme',               '"office"', 0),
    ('ui_language',            '"es"',     0),
    ('engine_max_concurrency', '8',        0),
    ('logs_retention_days',    '30',       0),
    ('app_autostart',          'true',     0);
-- Claves de licencia (las escribe solo licensing.py):
--   license_jwt, license_checked_at, trial_started_at,
--   license_last_seen_at, license_grace_started_at, license_grace_uptime_s
"""
