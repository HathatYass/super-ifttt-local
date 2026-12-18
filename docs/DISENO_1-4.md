# Super IFTTT Local — Diseño, puntos 1–4

> Continúa en [`DISENO_5-9.md`](DISENO_5-9.md) (editor, temas, instalador, pruebas y roadmap). Desde entonces existen también `tests/`, `scripts/*.ps1`, `tools/license-issuer/` y `.github/workflows/ci.yml`.

Estado: esqueleto que se puede compilar y ejecutar. Los puntos 5–9 quedan pendientes de confirmación.

---

## 0. Cambios respecto al encargo (decididos, no opcionales)

| Pedido | Decisión | Motivo |
|---|---|---|
| `tauri-plugin-tray` | **No existe en Tauri v2.** La bandeja es `tauri` con la feature `tray-icon`. | API de v2 |
| `tauri-plugin-shell` | **Descartado.** El sidecar se lanza con `tokio::process`. | Hace falta control directo de `CREATE_NO_WINDOW`, del Job Object y de los pipes. Además, la webview no debe tener capacidad de ejecutar procesos. |
| — | Se añaden `single-instance`, `autostart`, `dialog`, `notification` y `log`. | Doble clic con la app en bandeja; clave `HKCU\…\Run`; confirmación nativa; avisos (toasts) del sistema; log de Rust. |
| Dependencias Python | Se añaden `croniter`, `jsonschema` y `PyYAML`. | Cron, validación de parámetros y reglas, `config.yaml`. |
| Tablas | Se añaden `execution_steps`, `rule_secret_usage`, `usage_daily` y `schema_migrations`. | Historial por paso, aviso de secreto en uso, límite diario de licencia, auditoría de migraciones. |
| Nuitka | `--standalone` (carpeta `engine\`), **no** `--onefile`. | `onefile` descomprime en `%TEMP%` en cada arranque: más lento y más falsos positivos de antivirus. Inno Setup oculta la carpeta igualmente. |
| «Kill mutuo» | Si Tauri muere, el motor muere siempre (Job Object + EOF + watchdog). Si el motor muere, Tauri **lo relanza** (no se cierra). | Cerrar la app por un fallo del motor es peor experiencia que reiniciarlo. |

## 0.1 Supuestos (marcados en el código como `S-xx`)

- **S-01**: los datos van en `%APPDATA%\SuperIFTTT\` (Roaming): `superifttt.db`, `config.yaml`, `logs\` y, en v2, `plugins\`.
- **S-02**: el autoarranque lo gestiona la app (ajuste `app_autostart`). Inno Setup solo borra la clave al desinstalar.
- **S-03**: offline solo se puede detectar que el reloj se ha **retrasado** más de 24 h respecto a la última hora vista. Un salto hacia delante no se distingue de un PC apagado varios días.
- **S-04**: los 7 días de gracia cuentan **tiempo de uso** con reloj monotónico, no días de calendario.
- **S-05**: durante la gracia, la caducidad se evalúa con `max(ahora, última hora vista)`, así que retrasar el reloj no alarga la prueba.
- **S-06**: `max_plugins` = número de plugins **distintos** usados por las reglas activas.
- **S-07**: sin recuperación (catch-up) de ejecuciones cron perdidas con el PC apagado. La gracia de retraso (misfire) es de 60 s.
- **S-08**: el scheduler duerme en tramos de 30 s para absorber cambios de hora (DST o NTP).
- **S-09**: el `machine_id` usa MachineGuid, CPU ProcessorId, el serial de la placa y el serial del disco con Index 0. Basta con que coincidan 3 de 4.
- **S-10**: en v1 se guarda una copia de `trial_started_at` en `HKCU\Software\SuperIFTTT`, para que borrar la base de datos no reinicie la prueba.
- **S-11**: el OCR de PDF escaneado llega en v1 (hay que rasterizar antes). El MVP solo procesa imágenes.
- **S-12**: en v2, los plugins externos se ejecutarán en un **proceso hijo** con el mismo contrato `execute(ctx, params)`. En v1, los permisos del manifiesto se aplican en la API de `ctx` y no constituyen un sandbox.
- **S-13**: «Modo solo lectura» = las reglas existentes **siguen ejecutándose**, pero no se pueden crear, editar, activar ni borrar reglas ni secretos. Al agotarse la gracia se pasa a `LOCKED` y la ejecución se detiene.

---

## 1. Estructura de carpetas

Leyenda: ✅ = el archivo ya existe en este esqueleto. El resto es el plan.

```
super-ifttt-local/
├─ package.json  pnpm-lock.yaml  vite.config.ts  svelte.config.js  tsconfig.json  index.html
├─ .gitignore                      # target/, dist/, gen/, .venv/, build/, *.db, scripts/keys/
├─ docs/
│  └─ DISENO_1-4.md ✅
│
├─ src/                            # ── FRONTEND (Svelte 5 + Vite + TS) ──
│  ├─ main.ts
│  ├─ App.svelte                   # layout + router por estado ($state), sin librería de rutas
│  ├─ app.css                      # @import themes/*.css + reset
│  ├─ themes/
│  │  ├─ tokens.css                # :root (Oficina) y html.hacker — punto 6
│  │  ├─ office.css                # ajustes específicos de componentes
│  │  └─ hacker.css                # translateY al pulsar, scanlines, etc.
│  ├─ assets/fonts/
│  │  ├─ Silkscreen-Regular.woff2  Silkscreen-Bold.woff2      # OFL, local (sin CDN)
│  │  └─ IBMPlexSans-*.woff2  IBMPlexMono-*.woff2             # SUPUESTO tipografía Oficina (se confirma en el punto 6)
│  └─ lib/
│     ├─ api/
│     │  ├─ ipc.ts                 # wrappers tipados de invoke() — 1 función por comando de build.rs
│     │  ├─ events.ts              # listen engine://status|ready|log|execution|license
│     │  └─ types.ts               # Rule, RuleDefinition, Execution, LogEvent, LicenseStatus, AppError
│     ├─ stores/
│     │  ├─ engine.svelte.ts       # estado del motor (Starting/Running/Restarting/Failed)
│     │  ├─ rules.svelte.ts
│     │  ├─ logs.svelte.ts         # ring buffer de 5000 eventos + filtros
│     │  ├─ license.svelte.ts
│     │  └─ theme.svelte.ts        # clase en <html> + persistencia en ui_theme
│     ├─ i18n/
│     │  ├─ index.ts               # t('clave'), plural, formato de fecha
│     │  ├─ es.json                # MVP
│     │  └─ en.json                # v1
│     └─ components/
│        ├─ layout/    Sidebar.svelte  TopBar.svelte  StatusBar.svelte  EngineBanner.svelte
│        ├─ rules/     RuleList.svelte  RuleListItem.svelte  RuleToolbar.svelte
│        ├─ editor/    RuleEditor.svelte  WhenBlock.svelte  IfBlock.svelte  ThenBlock.svelte
│        │             ConditionGroup.svelte  ConditionRow.svelte  ActionStep.svelte
│        │             SchemaForm.svelte (formulario desde params_schema)  SecretPicker.svelte
│        │             TemplateInput.svelte ({{trigger.file.path}} con autocompletado)
│        ├─ logs/      LogViewer.svelte (virtualizado)  LogFilters.svelte
│        ├─ history/   ExecutionList.svelte  ExecutionDetail.svelte  StepTimeline.svelte
│        ├─ settings/  SettingsPage.svelte  LicensePanel.svelte  SecretsPanel.svelte  ThemePicker.svelte
│        └─ ui/        Button  Input  Select  Toggle  Badge  Panel  Modal  Tooltip  EmptyState (.svelte)
│
├─ src-tauri/                      # ── CAPA RUST ──
│  ├─ Cargo.toml ✅
│  ├─ build.rs ✅                  # lista blanca de comandos (AppManifest)
│  ├─ tauri.conf.json ✅
│  ├─ capabilities/
│  │  └─ main.json ✅              # solo allow-<comando> + escuchar eventos
│  ├─ icons/
│  │  ├─ icon.ico ✅ 32x32.png ✅ 128x128.png ✅   # PROVISIONALES (relleno pistacho)
│  │  └─ tray.ico  tray-paused.ico
│  └─ src/
│     ├─ main.rs ✅                # ventana, bandeja, atajos, cierre→bandeja, plugins
│     ├─ commands.rs ✅            # 22 comandos IPC + validación + confirmación nativa
│     └─ sidecar.rs ✅             # supervisor, JSON-RPC, heartbeat, Job Object
│
├─ src-python/                     # ── MOTOR PYTHON (sidecar) ──
│  ├─ pyproject.toml ✅
│  └─ superifttt/
│     ├─ __init__.py ✅  __main__.py ✅          # argumentos, reserva de stdout, códigos de salida
│     ├─ orchestrator.py ✅        # arranque, dispatch JSON-RPC, config.yaml, LogPump
│     ├─ rpc_transport.py ✅       # NDJSON stdin/stdout, códigos de error
│     ├─ parent_watchdog.py ✅     # PID padre + heartbeat + os._exit de seguridad
│     ├─ scheduler.py ✅           # cron, interval, file_watch, hotkey, startup, manual
│     ├─ rule_engine.py ✅         # condiciones, plantillas, reintentos, timeouts, concurrencia
│     ├─ plugin_base.py ✅         # ActionPlugin, PluginManifest, Result, ExecutionContext
│     ├─ plugin_registry.py ✅
│     ├─ plugin_loader_zip.py      # v2: .zip firmado Ed25519
│     ├─ secret_resolver.py ✅     # interfaz + Windows + stubs macOS/Linux + memoria
│     ├─ redaction.py ✅
│     ├─ licensing.py ✅
│     ├─ db/
│     │  ├─ __init__.py ✅         # Database + repositorios
│     │  └─ migrations/
│     │     ├─ __init__.py ✅
│     │     └─ m0001_init.py ✅    # DDL completo (punto 4)
│     └─ plugins/
│        ├─ __init__.py ✅         # BUILTIN_PLUGINS (lista explícita)
│        ├─ http_request.py ✅
│        ├─ ocr.py ✅
│        ├─ files.py  email_smtp.py  notify.py  run_script.py  sqlite_query.py
│
├─ vendor/                         # Git LFS, no se compila
│  └─ tesseract/                   # tesseract.exe + DLLs + tessdata/{spa,eng}.traineddata
│
├─ scripts/
│  ├─ build_engine.ps1             # Nuitka --standalone → build/engine/
│  ├─ build_app.ps1                # pnpm tauri build --no-bundle
│  ├─ build_installer.ps1          # iscc installer/SuperIFTTT.iss
│  ├─ release.ps1                  # los tres + firma Authenticode
│  └─ installer/
│     ├─ SuperIFTTT.iss            # punto 7
│     ├─ wizard.bmp  wizard-small.bmp
│     └─ licencia_es.rtf
│
├─ tools/
│  └─ license-issuer/              # INTERNO, nunca se distribuye
│     ├─ gen_keys.py               # par Ed25519 (privada fuera del repo)
│     └─ issue.py                  # código de equipo → JWT
│
└─ tests/
   ├─ python/
   │  ├─ conftest.py               # Database en tmp, InMemoryResolver, reloj falso
   │  ├─ unit/        test_conditions.py  test_templates.py  test_rule_engine.py  test_scheduler.py
   │  │               test_redaction.py  test_licensing.py  test_secret_resolver.py  test_manifest.py
   │  └─ integration/ test_rpc_roundtrip.py  test_migrations.py  test_plugin_http.py  test_plugin_ocr.py
   │                  test_plugin_files.py  test_plugin_email.py (aiosmtpd)  test_watchdog.py
   ├─ rust/                        # src-tauri/tests/ (validación de comandos, protocolo)
   └─ e2e/                         # WebdriverIO + tauri-driver
      ├─ wdio.conf.ts
      └─ specs/  create_rule.e2e.ts  run_rule.e2e.ts  theme_switch.e2e.ts  license.e2e.ts
```

### Distribución instalada (lo que ve el usuario)

```
C:\Program Files\Super IFTTT Local\
├─ SuperIFTTT.exe          ← el icono del escritorio apunta aquí
├─ engine\                 ← Nuitka standalone (superifttt-engine.exe + DLLs)
└─ tesseract\              ← tesseract.exe + tessdata\
%APPDATA%\SuperIFTTT\      ← superifttt.db, config.yaml, logs\, (v2) plugins\
```

---

## 2. Capa Rust

Archivos: `src-tauri/src/main.rs`, `commands.rs`, `sidecar.rs`, `Cargo.toml`, `build.rs`, `capabilities/main.json` y `tauri.conf.json`.

### Ciclo de vida
1. `single-instance` se registra primero. Si la app ya está en marcha, la nueva instancia muestra la ventana existente y sale.
2. `setup()` crea la bandeja, registra el atajo `Ctrl+Alt+Space` (mostrar/ocultar), lanza el supervisor y muestra la ventana, salvo con `--minimized` (autoarranque).
3. Cerrar la ventana la **oculta**. Solo «Salir» en la bandeja termina la app: `system.shutdown` → hasta 3 s de espera → kill → `app.exit(0)`.

### Supervisor del motor (`sidecar.rs`)

| Mecanismo | Qué cubre |
|---|---|
| Job Object `KILL_ON_JOB_CLOSE` | Tauri muere por cualquier causa (crash, taskkill) → Windows mata el motor **y sus hijos** (tesseract, scripts). |
| Cierre de stdin | El motor ve EOF y sale con código 3. |
| `ParentWatchdog` (Python) | El PID padre ya no existe (vigilado con un HANDLE, inmune a la reutilización de PID) o no llega ningún ping en 30 s. Tras 8 s, `os._exit`. |
| Heartbeat Rust | `system.ping` cada 5 s; con 3 fallos seguidos, kill y relanzamiento. |
| Relanzamiento | Backoff de 1, 2, 4, 8 y 16 s; más de 5 caídas en 120 s → estado `Failed`, notificación y botón «Reiniciar motor». |
| Código de salida 78 | Error de configuración o migración: **no se reintenta**. |

### Protocolo JSON-RPC (NDJSON sobre stdin/stdout)

- Rust → motor: solo **peticiones**. Los métodos se listan en la cabecera de `orchestrator.py`.
- Motor → Rust: respuestas y **notificaciones de una lista blanca**: `engine.ready`, `log.batch`, `execution.update`, `license.changed`, `hotkeys.changed`, `ui.notify`. Rust las reenvía a la webview como eventos `engine://…` o las convierte en avisos (toasts) nativos.
- Códigos de error: los estándar −32700…−32603, más los de aplicación −32001 VALIDATION, −32004 NOT_FOUND, −32009 CONFLICT, −32010 LICENSE_LIMIT y −32011 READ_ONLY. Se traducen a `{code, message}` en `commands.rs`.
- Límite de 4 MiB por mensaje.

### Seguridad IPC
- La **lista blanca doble** (`build.rs` + `capabilities/main.json`) incluye 22 comandos. La webview **no** tiene permisos `shell`, `fs`, `dialog` ni `notification`: todo pasa por los comandos propios.
- Validación en Rust: argumentos struct con `deny_unknown_fields`, UUID canónico, longitudes, rangos, enumeraciones, tamaño de la definición (≤ 256 KB), formato del JWT y patrón `secret://`.
- Las acciones destructivas (`delete_rule`, `delete_secret`) muestran un **diálogo nativo desde Rust**, serializado con `ConfirmGate`. Una webview comprometida no puede saltárselo.
- Las claves `license_*` y `trial_*` no se pueden escribir desde la UI.
- CSP estricta y `freezePrototype`.

---

## 3. Motor Python

| Archivo | Responsabilidad | Piezas clave |
|---|---|---|
| `__main__.py` | Entrada | `claim_stdout()` **antes** de cualquier import; códigos de salida 0, 3 y 78. |
| `rpc_transport.py` | Transporte | Hilo lector de stdin, escritura con lock, `Redactor` aplicado a **toda** la salida. |
| `orchestrator.py` | Arranque y dispatch | Tabla `methods`; `WRITE_METHODS` bloqueados en solo lectura; `LogPump` (lotes de 250 ms → SQLite + `log.batch`); `config.yaml`. |
| `scheduler.py` | Disparadores | `CronSource`, `IntervalSource`, `FileWatchSource` (watchdog + debounce), `StartupSource`, `PassiveSource` (hotkey/manual). |
| `rule_engine.py` | Ejecución | `validate_definition`, `evaluate` (all/any/not, 14 operadores, sin `eval`), `render` ({{ruta}}), `RuleEngine.submit/_run/_run_step`. |
| `plugin_base.py` | Contrato v1 = v2 | `ActionPlugin.execute(ctx, params) -> Result`, `PluginManifest` (id, semver, permisos, params_schema con `x-secret`), `ExecutionContext`. |
| `secret_resolver.py` | Secretos | `SecretResolver` (ABC), `WindowsCredentialResolver` (WinVault forzado: compatible con Nuitka), stubs para macOS/Linux, `InMemoryResolver`. |
| `redaction.py` | Redacción | Por valor (secretos registrados) y por clave (`password`, `token`…). `RedactionFilter` en **cada** handler. |
| `licensing.py` | Licencia | JWT EdDSA, `machine_id` con tolerancia, `LicenseMode` (6 estados), gracia por uso monotónico, límites del plan. |

### Flujo de una ejecución
```
TriggerSource.emit → RuleEngine.submit
  ├─ licencia (límite diario)        → skipped LICENSE_*
  ├─ política "skip" y ya en curso   → skipped ALREADY_RUNNING
  └─ create_task(_run)
       gate por regla (queue=Lock | parallel=Semaphore) + semáforo global
       asyncio.timeout(policy.timeout_s)
         evaluate(conditions)        → skipped CONDITIONS_FALSE
         por cada paso:
           render(params) → validate_params → _resolve_secrets (QUITA el campo, ctx.secrets[campo] = valor)
           reintentos: run_in_executor + wait_for(timeout) → execution_steps (salida redactada)
```

### Secretos: dónde nunca aparecen
- Al **guardar una regla**, un campo `x-secret` con texto en claro se rechaza (verificado en la prueba de humo). `secret://` en un campo no secreto también se rechaza.
- En ejecución, el plugin recibe `ctx.secrets["bearer_token"]` y `params` ya no contiene el campo.
- Para valores derivados (base64 de `user:pass`) existe `ctx.mark_sensitive()`.

---

## 4. Esquema SQLite

El DDL completo está en `src-python/superifttt/db/migrations/m0001_init.py`.

| Tabla | Propósito | Índices |
|---|---|---|
| `schema_migrations` | Auditoría (versión, checksum). La versión real está en `PRAGMA user_version`. | PK |
| `rules` | UUID, nombre único activo (NOCASE), `definition_json`, `revision` (bloqueo optimista), borrado lógico | `ux_rules_name_active`, `ix_rules_enabled` |
| `executions` | Estado, `skip_reason`, error, tiempos y `duration_ms` generado | `(rule_id, id DESC)`, `(status, id DESC)`, `queued_at`, parcial `queued/running` |
| `execution_steps` | Un registro por paso **e intento**; salida redactada (≤ 64 KB) | `UNIQUE(execution_id, step_index, attempt)` |
| `logs` | `ts`, nivel, `source`, `rule_id`, `execution_id`, mensaje redactado | `ts`, `(level, ts)`, parciales `(rule_id, ts)` y `execution_id` |
| `settings` | Clave → JSON. Semillas de UI y motor; claves de licencia | PK |
| `plugins_registry` | Manifiesto, permisos concedidos; en v2 `package_sha256` y `signature_key_id` (CHECK obligatorio si es `external`) | PK |
| `secrets_refs` | **Solo** referencia, tipo, etiqueta, backend, último uso. Sin columna de valor | PK |
| `rule_secret_usage` | Regla ↔ secreto (`ON DELETE RESTRICT` en el secreto) | PK + `ref` |
| `usage_daily` | Ejecuciones por día local (límite de licencia) | PK |

Convenciones: tablas `STRICT`, tiempos en ms Unix UTC, JSON con `CHECK (json_valid(...))`, WAL y `foreign_keys=ON`. Las migraciones son módulos Python (sin archivos de datos para Nuitka) y el checksum impide editar una migración ya publicada.

---

## Verificación realizada

| Prueba | Resultado |
|---|---|
| `cargo check` (Linux) | Compila sin avisos |
| `cargo check --target x86_64-pc-windows-msvc` | Compila (incluye Job Object y `creation_flags`). Solo avisa de que aquí no hay compilador de recursos de Windows |
| `ruff` (E, F, B) en el motor | Sin errores |
| Prueba de humo del motor por JSON-RPC | `engine.ready` en modo trial → ping → método desconocido −32601 → secreto en claro rechazado → regla guardada → ejecución HTTP `success` con token → **el token no aparece ni en RPC ni en la base de datos** (sale como `[REDACTADO]`) → logs consultables → borrado → apagado con código 0 |
| Cierre de stdin | Código de salida 3 |
| `config.yaml` inválido | Código de salida 78 |

**No verificado:** ejecución real en Windows (Credential Manager, `OpenProcess` del watchdog, CIM del `machine_id`, Tesseract), plugins `files`, `email_smtp`, `notify`, `run_script` y `sqlite_query` (solo nombrados), ni el frontend (solo el árbol).
