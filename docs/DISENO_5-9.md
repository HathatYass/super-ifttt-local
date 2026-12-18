# Super IFTTT Local — Diseño, puntos 5–9

Continúa a `DISENO_1-4.md`. Las decisiones cerradas y los supuestos S-01…S-13 siguen vigentes; aquí se añaden S-14…S-17.

## 0. Cambios en el código de los puntos 1–4

Se hicieron al construir y probar los puntos 5–9.

| Archivo | Cambio | Motivo |
|---|---|---|
| `rule_engine.py` | Un campo secreto solo acepta una referencia **bien formada** (`SECRET_REF_RE`) | **Fallo encontrado por las pruebas:** `secret://SMTP/X` se aceptaba al guardar y fallaba al ejecutar |
| `orchestrator.py` | `_schedule_enabled_rules()`: una regla dañada se desactiva y se registra en el log | **Fallo encontrado por las pruebas:** una sola fila corrupta tumbaba el motor al arrancar y el supervisor entraba en un bucle de reinicios |
| `licensing.py` | `powershell.exe` se lanza con su ruta absoluta (`%SystemRoot%\System32\…`) | Evita que un `powershell.exe` colocado en el PATH o en la carpeta de trabajo suplante al del sistema |
| `licensing.py` | La clave pública se lee de `_license_key.py`, que genera el build | La clave de producción no se versiona; en desarrollo cualquier JWT da `INVALID` |
| `maintenance.py` + `__main__.py` | Modos `--self-test` y `--purge-secrets` | El build valida el binario Nuitka y el desinstalador borra las credenciales |
| `commands.rs` / `sidecar.rs` | `sync_autostart` al recibir `engine.ready`; `AppError.details` | El autoarranque lo aplica la app, no el instalador (S-02); la UI muestra los errores de cada campo |
| `pyproject.toml` | Configuración de pytest (`pythonpath`, ámbito del bucle) y de ruff (120 columnas, excepciones solo para pruebas) | Basta con `pytest` y `ruff check` sin argumentos |

## 0.1 Supuestos nuevos

- **S-14**: hacen falta colores de estado que el encargo no define. Son derivados y pasan WCAG AA:
  - Oficina: `--success #6E9150`, `--warning #A66F1C`, `--danger #A63D2F`.
  - Hacker: `--success = #39FF14`, `--warning #FFD23F`, `--danger = #FF6B35` (el «naranja fuego»).
- **S-15**: un parámetro cuyo nombre acaba en `path`/`file`/`folder`/`dir` muestra el botón «Examinar…», que abre el diálogo nativo de Rust. Más adelante será una anotación explícita en el esquema (`x-widget: "path"`, v1).
- **S-16**: la razón social del editor (`AppPublisher`) y el EULA en RTF están pendientes. El `.iss` lleva marcadores.
- **S-17**: planes comerciales provisionales (0 = sin límite). Se cambian en `tools/license-issuer/issue.py` sin tocar la app.
- **S-18**: email con usuario + contraseña (o «contraseña de aplicación» de Microsoft 365/Gmail). OAuth2 queda para v2.
- **S-19**: los scripts `.py` usan el Python del cliente (`python_path` en `config.yaml` o el lanzador `py.exe`); la app no instala Python.

| Plan | `max_rules` | `max_plugins` | `max_executions_per_day` |
|---|---|---|---|
| Prueba (14 días) | 10 | 7 | 500 |
| basic | 25 | 4 | 2 000 |
| pro | 200 | 0 | 20 000 |
| business | 0 | 0 | 0 |

---

## 5. Editor visual de reglas

Capturas reales: `docs/capturas/oficina-editor.png`, `hacker-editor.png`, `oficina-validacion.png`, `oficina-entonces.png` y `hacker-entonces.png`.

### 5.1 Pantalla

```
┌────────────────────────────── TopBar: logo · estado motor · pausa · licencia · tema ─┐
│ Sidebar (reglas)   │  Editor                                                          │
│  + Nueva regla     │  Nombre ............  [rev 3] [● Activa] [▶ Ejecutar] [Guardar]  │
│  ▤ Facturas → OCR ●│  ┃                                                               │
│  ◷ Informe lunes  ○│  ◆ CUÁNDO   tarjetas de 6 tipos + su configuración                │
│  ⌨ Copiar firma   ●│  ┃                                                               │
│                    │  ◆ SI       grupo [Todas|Alguna] → filas campo·operador·valor     │
│                    │  ┃                                                               │
│                    │  ◆ ENTONCES pasos 1..n (↑ ↓ ✕), «+ Añadir acción»                 │
│                    │  ▸ Avanzado: concurrencia, tiempo máximo                          │
├────────────────────┴──────────────────────────────────────────────────────────────────┤
│ Logs en tiempo real (nivel, filtro por regla, pausa del scroll, 5 000 líneas)          │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 5.2 Decisiones

1. **Tres bloques en una columna unidos por una «espina» vertical.** No hay lienzo de nodos. El orden visual coincide con el de ejecución, y Tab recorre la regla de arriba abajo.
   - Cada bloque tiene su color de etiqueta: `--block-when`, `--block-if` y `--block-then`.
   - En el tema Hacker las etiquetas usan la fuente pixel con el prefijo `$ `.
2. **Cuándo.** Seis tarjetas, una por disparador (archivo, hora, intervalo, atajo, al arrancar, manual). Elegir una sustituye la configuración por `defaultConfig()` del tipo (`model.ts › TRIGGERS`).
   - El cron tiene preajustes y una descripción en español (`describeCron`): «Lunes a viernes a las 09:00».
3. **Si.** Un árbol de `all`/`any` con hojas `{field, op, value}`, que es exactamente el JSON del motor, de modo que no hay traducción ni `eval`.
   - La UI permite **3 niveles** (`MAX_UI_DEPTH`); el motor admite 8.
   - Los operadores se filtran según el tipo de la variable (`OPS_BY_TYPE`). `exists` e `is_empty` no muestran el campo de valor.
   - Un bloque Si vacío significa «siempre». Lo dice el propio bloque, para que no parezca un error.
4. **Entonces.** Pasos ordenados (máximo 20). El selector lista los manifiestos que publica el motor (`plugins.list`); la UI no conoce los plugins de antemano.
   - El formulario de cada paso se **genera a partir del `params_schema`** (`SchemaForm.svelte`):

| Esquema | Control |
|---|---|
| `x-secret: true` | Desplegable de referencias `secret://…`; nunca un campo de texto |
| `enum` | `<select>` |
| `boolean` | Casilla |
| `integer` / `number` | Campo numérico con `minimum`/`maximum` |
| `object` con `additionalProperties: string` | Lista clave-valor (cabeceras) |
| `string` (`x-multiline` → textarea) | Campo de texto con insertor de variables `{{…}}` y, si es una ruta, «Examinar…» (S-15) |
| Cualquier otro | Editor JSON |

5. **Variables.** `availableVariables(def, stepIndex)` ofrece las del disparador, las de `now.*` y las salidas de los **pasos anteriores**, nunca las de pasos posteriores.
   - Al reordenar o borrar pasos, `brokenReferences()` marca en rojo cualquier `{{steps.aX…}}` que haya quedado huérfano.
6. **Validación en dos capas con las mismas rutas.**
   - El cliente (`validate()`) y el motor (`validate_definition`, error `-32001` con `data.errors`) producen claves como `actions/a1/url`. `parseServerErrors` las pinta en el mismo campo.
   - Los errores aparecen al intentar guardar o al tocar el campo, no mientras se escribe.
7. **Guardado.** «Guardar» solo se activa si hay cambios; también funciona con `Ctrl+S`.
   - Concurrencia optimista: se envía `expectedRevision` y, si responde `-32009`, se muestra «cambió en otra ventana» sin sobrescribir.
   - Las reglas nuevas se crean **desactivadas**. Activarlas es un gesto explícito, porque es el que pasa por los límites de licencia.
8. **Acciones destructivas.** Borrar una regla o un secreto abre un **diálogo nativo** desde Rust (`confirm_destructive`), que el WebView no puede saltarse.
   - Los plugins con `destructive: true` (archivos) muestran un aviso en el paso.
9. **Modo solo lectura** (licencia en gracia, caducada o bloqueada): la espina se atenúa (`.locked`), los controles quedan desactivados y un banner explica el motivo y cómo resolverlo.
10. **Sin arrastrar y soltar en el MVP.** Se usan los botones ↑↓, que son accesibles por teclado y lector de pantalla y fáciles de probar. El arrastre llega en v1 como un añadido, sin cambiar el modelo.

### 5.3 Archivos

- `src/lib/editor/model.ts`: lógica pura, sin Svelte, cubierta por vitest.
- `components/editor/`: `RuleEditor`, `Block`, `WhenBlock`, `IfBlock`, `ConditionGroup` (recursivo), `ConditionRow`, `ThenBlock`, `ActionStep` y `SchemaForm`.

---

### 5.4 Pantallas del MVP: Historial, Contraseñas, Licencia y Ajustes

Se navega con pestañas en la barra superior (`app.view`, sin librería de rutas). La lista de reglas solo aparece en «Reglas»; el registro de actividad sigue abajo en todas. El chip de licencia lleva a «Licencia». Capturas: `docs/capturas/oficina-historial.png`, `hacker-historial.png`, `oficina-contrasenas.png`, `hacker-licencia.png` y `oficina-ajustes.png`.

| Pantalla | Qué hace | Decisiones |
|---|---|---|
| **Historial** (`HistoryView.svelte`) | Tabla paginada de 50 en 50 (`before_id`), filtros por regla y estado. Al pulsar una fila, panel con disparador, pasos (intento, duración, error, salida JSON plegable), registro de esa ejecución y enlace a la regla | Se refresca solo cuando termina una ejecución (`app.executionTick`, con espera de 400 ms). Los motivos del motor (`CONDITIONS_FALSE`, `LICENSE_*`…) se traducen a frases. Todo llega ya redactado |
| **Contraseñas** (`SecretsView.svelte`) | Alta, reemplazo de valor y borrado. El identificador se genera a partir del nombre (`slugify`: «API del Banco Ñ» → `api-del-banco-n`) y se ve la referencia final `secret://…` | El valor va en un campo de contraseña con botón «Mostrar», se vacía al guardar y **no vuelve nunca**: la lista solo tiene metadatos. Borrar está desactivado si alguna regla lo usa; si el motor lo rechaza, se dice qué reglas lo usan. La confirmación es el diálogo nativo de Rust |
| **Licencia** (`LicenseView.svelte`) | Estado con explicación en lenguaje llano por modo, consumo frente al plan (3 barras), código de equipo en grupos de 8 con «Copiar», y activación pegando la clave | La clave se valida en el cliente antes de enviarla. Activar funciona en cualquier modo. Barras: aviso ≥ 80 %, peligro al llegar al límite, «sin límite» si es 0 |
| **Ajustes** (`SettingsView.svelte`) | Tema, idioma, abrir al iniciar Windows, ejecuciones simultáneas (1–32), días de historial (1–365), estado y reinicio del motor, carpeta de datos | Cada cambio se guarda al momento con «✓ Guardado». Rangos validados en el cliente (y otra vez en Rust y Python). El idioma cambia en caliente |

Cambios en el motor que estas pantallas necesitaban:
- `license.status` devuelve también `usage` (`rules`, `plugins`, `executions_today`).
- **Fallo corregido:** `settings.set` estaba bloqueado en solo lectura, así que con la prueba caducada no se podía ni cambiar el tema. Ahora solo se bloquean reglas y secretos.
- **Fallo corregido:** la retención solo borraba logs y las ejecuciones crecían sin fin. Ahora `ExecutionsRepo.purge_older_than` borra también las ejecuciones terminadas (y sus pasos, en cascada).
- El campo `url` del plugin HTTP tiene título («URL»).

Ventana mínima (960 px): por debajo de 1180 px el selector de tema sale de la barra (sigue en Ajustes y con `Ctrl+Mayús+T`) y el estado del motor queda en su punto con tooltip. Lo comprueba UI-11.

## 6. Sistema de temas

### 6.1 Tokens (`src/themes/tokens.css`, la única fuente de verdad)

| Token | Oficina (`:root`) | Hacker (`html.hacker`) |
|---|---|---|
| `--bg-primary` / `--bg-secondary` / `--bg-elevated` | `#F5F0E8` / `#EDE6D9` / `#FAF7F2` | `#0D0D0D` / `#1A1A1A` / `#252525` |
| `--accent-primary` / `--accent-secondary` / `--accent-warm` | `#A8C686` / `#8BAF6B` / `#C4A882` | `#39FF14` / `#2ECC10` / `#FF6B35` |
| `--text-primary` / `--text-secondary` | `#1A1A1A` / `#5C5C5C` | `#E0E0E0` / `#888888` |
| `--border` | `#D4C9B8` | `rgba(57,255,20,0.3)` |
| `--border-width` | 1px | 2px |
| `--radius` / `--radius-sm` | 8px / 4px | 0px / 0px |
| `--shadow` | `0 1px 3px rgba(0,0,0,0.08)` | `4px 4px 0px #39FF14` |
| `--shadow-pressed` | `none` | `4px 0px 0px #39FF14` |
| `--press-offset` | 0px | 4px |
| `--font-title` / `--font-body` | IBM Plex Sans | Silkscreen / IBM Plex Mono |
| `--title-prefix` | `''` | `'> '` (y un cursor `_` parpadeante en el logo) |

Hay colores derivados de estado y de log (S-14). Todas las fuentes van **incluidas** en `src/assets/fonts` y no se cargan de ningún CDN, porque la CSP lo prohíbe y la app es 100 % local.

### 6.2 Reglas de comportamiento

- **Botones** (`app.css`): `:active:not(:disabled) { transform: translateY(var(--press-offset)); box-shadow: var(--shadow-pressed); }`.
  - En Hacker, el botón **baja** 4 px y la sombra se reduce a `4px 0px 0px`, de modo que parece hundirse en su sombra.
  - En Oficina el desplazamiento es 0. No hay ningún `translateY` negativo en todo el código.
- **Hacker** no tiene ningún `border-radius` distinto de 0, ninguna sombra con desenfoque y ningún degradado. El foco se marca con un contorno sólido (`--focus-ring` sin blur).
- **Oficina**: radio máximo de 8 px, una sola sombra suave, sin `#FFFFFF`. El color más claro es `--bg-elevated #FAF7F2`.

### 6.3 Cambio en tiempo de ejecución (`src/lib/stores/theme.svelte.ts`)

1. **Antes de montar Svelte**, `main.ts` llama a `applyTheme(cached)` con el valor de `localStorage['superifttt.theme']`. Así no hay ni un fotograma con el tema equivocado.
2. `applyTheme` hace tres cosas:
   - alterna `html.hacker` y pone `data-theme`;
   - añade `theme-switching`, que **desactiva las transiciones durante 2 fotogramas** para que el cambio sea instantáneo y no un fundido de 120 ms con mezclas de colores;
   - guarda la caché local.
3. `setTheme` lo persiste en el motor (`set_setting('ui_theme')`, que está en la lista blanca de `commands.rs`).
4. Al arrancar, `syncThemeFromSettings` sincroniza el tema con la base de datos, que es la fuente de verdad (por ejemplo, tras restaurar una copia de seguridad).
5. Hay un selector en la TopBar y el atajo `Ctrl+Shift+T`.

### 6.4 Cumplimiento automático (`tests/frontend/design-lint.test.ts`)

El encargo dice «tokens explícitos, no dejados a la creatividad», así que hay una prueba que **falla el build** si alguien se salta las reglas. Comprueba que:
- los tokens tienen exactamente los valores del encargo;
- ningún componente usa colores, radios ni sombras literales, solo `var(--…)`;
- no hay degradados ni `#fff`/`white`;
- todas las sombras de Hacker tienen blur 0;
- el `translateY` del botón usa `--press-offset` y nunca un valor negativo;
- todas las parejas texto/fondo cumplen WCAG ≥ 4.5:1 en ambos temas.

**Contraste sobre paneles (resuelto):** `#888888` sobre `#252525` (bg-elevated de Hacker) da 4.3:1. El token `--text-secondary` lo fija el encargo y no se cambia; en su lugar, `.panel` redefine `--text-secondary: var(--text-secondary-elevated)`, que es `#A0A0A0` en Hacker (5.9:1) y el mismo `#5C5C5C` en Oficina (S-14). Así cualquier texto secundario dentro de un panel cumple AA sin tocar los componentes. La prueba de contraste comprueba el par nuevo y que `.panel` mantiene esa redefinición.

---

## 7. Instalador (Inno Setup)

### 7.1 Cadena de build (Windows)

```
scripts\release.ps1 -Version 0.2.0
 ├─ build_engine.ps1    clave pública → _license_key.py · Nuitka --standalone → build\engine\
 │                      · superifttt-engine.exe --self-test (si falla, no hay release)
 ├─ build_app.ps1       pnpm check + test (design-lint) · tauri build --no-bundle → build\app\SuperIFTTT.exe
 ├─ signtool            firma CADA exe (SmartScreen y los antivirus los miran uno a uno)
 ├─ build_installer.ps1 bootstrapper WebView2 · ISCC → build\installer\SuperIFTTT-Setup-0.2.0.exe (firmado)
 └─ .sha256
```

- Licencias: `tools/license-issuer/gen_keys.py` (una vez) e `issue.py` (por cliente; lee el «código de equipo» que muestra la app). La herramienta es interna y no se distribuye.
- **Nuitka va en `--standalone`, no en `--onefile`.** El modo onefile se descomprime en `%TEMP%` en cada arranque: es más lento, los antivirus lo marcan a menudo y deja restos. La carpeta `{app}\engine` queda oculta para el usuario de todos modos.

### 7.2 Decisiones del `.iss` (`scripts/installer/SuperIFTTT.iss`)

| Tema | Decisión |
|---|---|
| Ubicación | `{autopf}\Super IFTTT Local`. Pide admin, pero el diálogo permite instalar «solo para mí» en `%LOCALAPPDATA%\Programs` sin admin |
| Requisitos | x64, Windows 10 1809+ (`MinVersion=10.0.17763`, el mínimo de WebView2) |
| Icono | Icono en el escritorio **marcado por defecto** más una entrada en el menú Inicio. Al terminar, «Abrir Super IFTTT Local» |
| WebView2 | Se consulta el registro (EdgeUpdate `{F3017226-…}`). Si falta, se ejecuta el bootstrapper (unos 2 MB) en silencio; si falla, se muestra un mensaje con el enlace |
| Contenido | `SuperIFTTT.exe` · `engine\` (Nuitka) · `tesseract\` con `tessdata\spa,eng` (subproceso, nunca embebido) |
| Actualización | Restart Manager y `taskkill` de la app y del motor en `PrepareToInstall`. `[InstallDelete]` borra el motor anterior, porque las DLL cambian de nombre entre builds de Nuitka. Se conservan los datos y la licencia |
| Autoarranque | Lo escribe la app (S-02). El desinstalador borra los valores `Run` en sus dos variantes de nombre |
| Desinstalación | Pregunta, con **No por defecto**, si borrar los datos. Si responde «Sí», ejecuta `engine --purge-secrets` (Credential Manager) y luego borra `%APPDATA%\SuperIFTTT`. En modo silencioso nunca borra nada |
| Firma | Opcional con `/DSIGN`; firma también el desinstalador |
| Compresión | `lzma2/ultra64` sólida. Tamaño estimado del Setup: 35–45 MB, la mayor parte Tesseract y el runtime de Python |

### 7.3 Lo que ve el usuario final

Un único `Setup.exe`. Tras el asistente (idioma, licencia, «solo para mí» o «todos», icono), aparece un icono en el escritorio, y con doble clic se abre la ventana. No hay consola, ni Python, ni carpetas a la vista. Al cerrar la ventana la app queda en la bandeja. El motor nunca sobrevive a la app, gracias al Job Object y al watchdog.

---

## 8. Plan de pruebas

### 8.1 Pirámide y estado

| Capa | Dónde | Herramienta | Nº | Estado aquí |
|---|---|---|---|---|
| Unitarias motor | `tests/python/unit/` | pytest | 101 | ✅ todas pasan |
| Integración motor | `tests/python/integration/` | pytest + proceso real | 22 | ✅ todas pasan (OCR con Tesseract falso: solo fuera de Windows) |
| Unitarias frontend | `tests/frontend/` | vitest | 77 | ✅ (modelo del editor, lógica de pantallas, design-lint) |
| UI en modo mock | `tests/ui/editor-flow.ui.mjs` | Playwright | 11 | ✅ (editor, temas, las 4 pantallas, ventana mínima) |
| E2E app empaquetada | `tests/e2e/` | WebdriverIO + tauri-driver | 7 | ⏳ esqueleto: necesita Windows y el build (CI `package-e2e`) |
| Manual de release | `tests/e2e/specs/MANUAL.md` | checklist | 13 | ⏳ en una VM Windows 10 y 11 limpias |
| Estático | ruff · svelte-check · cargo check/clippy | — | — | ✅ ruff y svelte-check limpios; cargo check sin avisos en Linux y MSVC |

### 8.2 Unitarias: motor de reglas (lo crítico)

| ID | Qué se prueba | Archivo |
|---|---|---|
| U-01..03 | Los 14 operadores, `all`/`any`/`not`, límite de profundidad; campos ausentes → falso, nunca una excepción; regex con tope de 200 caracteres | `test_conditions_templates.py` |
| U-03 | Plantillas: `{{x}}` puro conserva el tipo, el mixto da texto, nunca se plantilla un `secret://`, sin acceso a atributos Python | ídem |
| U-04..06 | Validación: rutas de error, plugin desconocido, ids duplicados, **secreto en claro rechazado**, `secret://` fuera de campo secreto, ref mal formada, semántica de cron, intervalo y atajo | `test_rule_validation.py` |
| U-07..16 | Ejecución con variables entre pasos; condiciones falsas → `skipped`; **el secreto llega a `ctx.secrets`, no a `params`, y no aparece ni en logs ni en la BD**; secreto ausente; reintentos con backoff hasta éxito o agotarlos; `continue_on_error`; excepción del plugin aislada; timeout de paso **cooperativo**; timeout de regla; concurrencia `skip` / `queue` (pico 1) / `parallel` (pico = `max_parallel`); bloqueo por licencia; pausa (manual sí, automático no); contador diario; `drain` cancela | `test_rule_engine.py` |
| U-17..25 | Licencias: prueba de 14 días y caducidad; activación; código de equipo ↔ emisor; **tolerancia 3 de 4**; firma falsa o manipulada; caducidad; **reloj atrasado → gracia de solo lectura → LOCKED tras 7 días de uso**; deriva menor de 24 h tolerada; atrasar el reloj no alarga la prueba; corregir el reloj sale de la gracia; límites por plan; plan ilimitado | `test_licensing.py` |
| U-26..30 | Redactor (lo más largo primero, por clave y por valor, filtro de logging); gramática `secret://`; resolver en memoria; los stubs de macOS y Linux fallan de forma explícita | `test_redaction_secrets.py` |
| U-31..38 | Manifiesto (rechazos); **los manifiestos internos sobreviven `to_dict` → `from_dict`**, la prueba de que el contrato v1 sirve para los `.zip` de v2; claves desconocidas; registro sin duplicados ni permisos no declarados; normalización de atajos; enrutado de atajos; intervalo; **antirrebote de carpeta vigilada (5 escrituras → 1 disparo)** | `test_manifest_scheduler.py` |

### 8.3 Integración

| ID | Qué se prueba |
|---|---|
| I-01 | `engine.ready`; **cada línea de stdout es JSON-RPC** (nada de basura que rompa el protocolo) |
| I-02 | `-32601`, `-32700` con JSON roto, validación de argumentos; el motor sigue vivo después |
| I-03 | Flujo completo por RPC con servidor HTTP real: el secreto en claro se rechaza; el token **llega al servidor**; no aparece en ninguna línea RPC ni en el volcado de la BD |
| I-04 | Concurrencia optimista: `-32009` con una revisión obsoleta |
| I-05..07 | Códigos de salida: 0 al cerrar, **3 con stdin cerrado**, **78 con config inválida** (y stdout vacío) |
| I-08 | **Watchdog**: el proceso padre muere → el motor se cierra solo (`parent_exited`) en menos de 15 s |
| I-09 | Reinicio: ejecuciones huérfanas → `cancelled/ENGINE_RESTART`; **una regla corrupta se desactiva y el motor arranca** |
| I-10..14 | Migraciones: BD nueva, idempotentes, WAL, FKs activas, `secrets_refs` sin columna de valor; checksum manipulado → error; BD más nueva → error; un secreto en uso no se puede borrar (FK RESTRICT); tablas STRICT |
| I-15 | Plugin HTTP: un 503 se reintenta y luego da 200; la cabecera Bearer se inyecta y queda redactada en el historial |
| I-16..17 | Plugin OCR con **Tesseract falso como subproceso**: argumentos y `TESSDATA_PREFIX`; errores `OCR_FAILED`, `OCR_FORMAT`, `OCR_NOT_FOUND`, `OCR_MISSING` |

### 8.4 E2E (`tests/e2e/specs/flujo-completo.e2e.ts`)

El escenario de negocio es: «cuando llega una factura PDF a la carpeta, avisar al ERP por HTTP con un token».

- **E2E-01:** prueba de 14 días y un único motor hijo.
- **E2E-02:** el secreto nunca vuelve a la UI.
- **E2E-03:** se crea la regla Cuándo(carpeta) → Si(`.pdf`) → Entonces(HTTP) y se activa.
- **E2E-04:** el PDF dispara la regla y el `.txt` no; el token llega al servidor y no al visor de logs.
- **E2E-05:** el tema Hacker persiste tras reiniciar.
- **E2E-06:** con la ventana cerrada (en la bandeja), la regla sigue ejecutándose.
- **E2E-07:** matar la app **no deja el motor huérfano**.

Corre en un perfil aislado (`SUPERIFTTT_DATA_DIR` temporal) y con el Administrador de credenciales del runner, que es desechable. `SUPERIFTTT_SECRETS=memory` y `SUPERIFTTT_TEST_NO_TRIAL_MARKER` solo funcionan ejecutando el motor desde el código fuente; el ejecutable compilado los ignora.

Los selectores ya corresponden a las pantallas reales. El diálogo nativo de borrado, el instalador, los DPI y SmartScreen se cubren a mano (`MANUAL.md`, M-01…M-13).

### 8.5 CI (`.github/workflows/ci.yml`)

- **`engine`** (Linux): ruff, pytest y `--self-test`.
- **`frontend`** (Linux): svelte-check, vitest y la UI en modo mock con Playwright.
- **`rust`** (Windows): clippy con `-D warnings`.
- **`package-e2e`** (Windows, solo en `main`): Nuitka, Tauri y luego tauri-driver con WebdriverIO; sube `build/` como artefacto.

### 8.6 Criterios de salida de una release

- Toda la CI en verde.
- M-01…M-13 OK en Windows 10 22H2 y Windows 11 24H2 limpias.
- Cobertura de líneas ≥ 85 % en `rule_engine.py`, `licensing.py`, `redaction.py` y `secret_resolver.py` (`pytest --cov`; objetivo, aún no medido).
- Cero ocurrencias del valor de un secreto de prueba en `%APPDATA%\SuperIFTTT` tras E2E-04 (`findstr /s`).

---

## 9. Roadmap

**Supuesto de capacidad:** 2 desarrolladores. Las semanas son orientativas; los **criterios** son los que deciden si una fase está terminada.

### MVP (≈ 8 semanas): «vendible a una primera PYME piloto»

Alcance:
- Lo construido en este esqueleto.
- ~~Pantallas Ajustes / Licencia / Contraseñas / Historial de ejecuciones~~ ✅ hechas (§5.4).
- ~~Plugins `files`, `email_smtp`, `notify`, `run_script` y `sqlite_query`~~ ✅ hechos (§10).
- OCR de imágenes.
- Interfaz en español.
- Instalador firmado.

| # | Criterio de aceptación (medible) |
|---|---|
| M-1 | En una VM Windows 10 limpia: del doble clic en el Setup a la app abierta en **< 2 min**, sin instalar nada más (WebView2 incluido) |
| M-2 | Una regla cron de 1 minuto se ejecuta **1 440 veces en 24 h** sin perder ninguna y sin crecer la memoria (> 20 % = fallo) |
| M-3 | Carpeta vigilada: 100 archivos copiados de golpe → exactamente 100 ejecuciones, 0 duplicadas |
| M-4 | Matar `SuperIFTTT.exe` desde el Administrador de tareas → 0 procesos `superifttt-engine.exe` a los **10 s**. Matar el motor → la app lo reinicia en < 5 s |
| M-5 | `findstr /s` del valor de un secreto sobre `%APPDATA%\SuperIFTTT` → **0 coincidencias** |
| M-6 | Licencia: prueba, activación, otra máquina, cambio de un disco y reloj atrasado se comportan como en U-17…25, en hardware real (2 PCs distintos) |
| M-7 | Un usuario no técnico crea la regla «PDF en carpeta → mover a /Contabilidad + email» en **< 5 min** sin ayuda (5 de 5 usuarios en una prueba de usabilidad) |
| M-8 | Los dos temas pasan design-lint y la revisión visual de las 5 pantallas a 100 %, 150 % y 200 % DPI |
| M-9 | Arranque en frío hasta la ventana usable **< 3 s** en un i5 de 8 GB con SSD; RAM en reposo **< 150 MB** (app + motor) |

### v1 (≈ +10 semanas): «producto general»

Alcance:
- Interfaz en inglés completa.
- OCR de PDF escaneado (S-11).
- ~~Copia de `trial_started_at` en HKCU (S-10).~~ Hecho en el MVP (§11).
- Exportar e importar reglas (JSON sin secretos, solo referencias).
- Arrastrar pasos.
- Botón «Probar paso» (`plugin.test`).
- Plantillas de reglas para PYMES (facturas, copias de seguridad, informes).
- Actualizador con comprobación manual y hash firmado (sin telemetría).
- `x-widget` en los esquemas (S-15).
- Disparadores nuevos: webhook local por *named pipe* (sin TCP) y «proceso iniciado».

| # | Criterio |
|---|---|
| V1-1 | Las 138 claves de i18n traducidas; 0 cadenas en español con `ui_language=en` (prueba automática de claves) |
| V1-2 | OCR de un PDF de 10 páginas a 300 ppp **< 60 s**, con un 95 % de caracteres correctos en el corpus de facturas de prueba |
| V1-3 | Exportar una regla e importarla en otra máquina → misma definición; los secretos se piden y nunca viajan en el archivo |
| V1-4 | Borrar `superifttt.db` no reinicia la prueba de 14 días |
| V1-5 | Actualizar de MVP a v1 encima de la instalación: migración automática, 0 reglas perdidas, licencia intacta (prueba con 3 BD reales anonimizadas) |
| V1-6 | Accesibilidad: todo el editor se maneja con teclado; axe-core sin errores graves en ambos temas |

### v2 (≈ +12 semanas): «ecosistema»

Alcance:
- Plugins externos en `%APPDATA%\SuperIFTTT\plugins\*.zip`, firmados con Ed25519 y con manifiesto de permisos. Cargador `plugin_loader_zip.py` con el **mismo** `ActionPlugin` y `execute(ctx, params) -> Result`.
- Ejecución en un proceso hijo aislado (S-12), con diálogo de aprobación de permisos.
- SDK y plantilla de plugin.
- Builds de macOS y Linux: `SecretResolver` real con Keychain y Secret Service, y el empaquetado de cada plataforma.

| # | Criterio |
|---|---|
| V2-1 | Los 7 plugins internos **sin cambiar una línea** se empaquetan como `.zip` externos y pasan sus mismas pruebas de integración (la prueba `test_builtin_manifests_roundtrip_like_v2_zip` es el primer paso) |
| V2-2 | Un `.zip` con la firma alterada, sin firma o con un permiso no declarado se **rechaza** con un mensaje claro; 0 código ejecutado |
| V2-3 | Un plugin externo que se cuelga o consume CPU al 100 % no afecta al motor: se mata al vencer el timeout y las demás reglas siguen en hora |
| V2-4 | Un plugin sin `net.http` concedido no puede abrir conexiones (prueba con un plugin malicioso en el proceso aislado) |
| V2-5 | macOS 14+ y Ubuntu 24.04: E2E-01…07 en verde; secretos en Keychain y Secret Service |

---

## 10. Plugins del MVP y verificación en Windows

Los 7 plugins internos cumplen el mismo contrato que tendrán los externos de v2. Lo común (rutas seguras, procesos, salida de consola) está en `plugins/_common.py`.

| Plugin | Qué hace | Decisiones de seguridad y de Windows |
|---|---|---|
| `files` | Copiar, mover, renombrar, borrar, listar, comprobar | Borrar va a la **Papelera** por defecto (`SHFileOperationW` con deshacer). Conflictos: «factura (2).pdf» como el Explorador, reemplazar o fallar. Archivo abierto por otro programa → `FILES_LOCKED` reintentable |
| `email_smtp` | Enviar con CC/CCO, HTML y adjuntos (≤ 20 MB) | TLS obligatorio (STARTTLS o SSL) con certificado verificado; sin modo en claro. Cabeceras sin saltos de línea (no se pueden inyectar). Auth incorrecta no se reintenta; errores 4xx sí. Botón «Probar» = conectar e iniciar sesión sin enviar |
| `notify` | Toast de Windows | Recorte a 64/256 caracteres (lo que muestra Windows), así el historial enseña lo que vio el usuario. El instalador registra el `AppUserModelID` para que el aviso salga como «Super IFTTT Local» |
| `run_script` | `.ps1`, `.bat`/`.cmd`, `.py` | Intérpretes por ruta absoluta. PowerShell con `-ExecutionPolicy Bypass -NonInteractive`. En `.bat` se **rechazan** los metacaracteres de cmd (`" % ! ^ & \| < > ( )`, vulnerabilidad «BatBadBut») en vez de escaparlos. Tiempo agotado → se mata **el árbol** (`taskkill /T`). Salida a archivos temporales (últimos 64 KB); salida en cp850 se decodifica bien. Secreto opcional en `SUPERIFTTT_SECRET`, redactado si el script lo imprime |
| `sqlite_query` | Consultar o modificar la BD del cliente | Solo lectura por defecto (`mode=ro` + `query_only`). Una sentencia, parámetros `?`. `ATTACH` prohibido. BD bloqueada → reintentable; consultas largas se interrumpen al cancelar |
| `http_request`, `ocr` | (ya existían) | Ahora con títulos legibles en todos los campos |

**Política de rutas** (todas las rutas de todos los plugins): absolutas (`C:\…` o `\\servidor\…`); sin rutas de dispositivo ni nombres reservados (`CON`, `NUL`…); **nunca** dentro de `%APPDATA%\SuperIFTTT` ni de la carpeta de instalación (una regla no puede borrar la base de datos, la licencia ni el motor, ni siguiendo un enlace simbólico); escritura prohibida en Windows, Program Files y ProgramData\Microsoft.

**Certificados del sistema:** el motor usa el almacén de Windows (`truststore`) en lugar del paquete `certifi`. En PYMES con antivirus o proxy que inspecciona HTTPS (ESET, Kaspersky…), `certifi` haría fallar todas las llamadas HTTP y SMTP aunque el navegador funcione.

**Formularios:** los manifiestos declaran `x-widget` (`file`/`folder` → botón «Examinar…»), `x-multiline` y `x-enum-labels` (texto legible en los desplegables). El modo mock de la UI usa los manifiestos **reales** (`scripts/gen_mock_plugins.py`); una prueba falla si se desincronizan.

### Fallos encontrados por las pruebas (corregidos)

- Un certificado TLS no válido se notificaba como «datos inválidos»: en Python `SSLCertVerificationError` hereda también de `ValueError`.
- El editor fallaba al abrir una regla guardada sin bloque `policy` (válida para el motor).
- Los plugins HTTP y OCR mostraban claves técnicas (`image_path`, `json_body`) como etiquetas; las casillas mostraban su texto dos veces.
- Instalador: el aviso de error de WebView2 era un `MsgBox` que **bloqueaba** una instalación silenciosa; ahora es `SuppressibleMsgBox`. `/ALLUSERS` y `/CURRENTUSER` ahora se aceptan por línea de órdenes (despliegues masivos).
- E2E: lanzaba la app sin el motor al lado (`engine\`), cargaba `__dirname` en un módulo ESM, no tenía WebdriverIO instalado y «aislaba» el perfil con `%APPDATA%`, que Windows ignora (lo resuelve por API). La app acepta ahora `SUPERIFTTT_DATA_DIR`.

### Verificación en Windows (CI)

No hay un Windows en este entorno, así que la verificación en Windows está automatizada en `.github/workflows/ci.yml`:

| Job | Qué demuestra |
|---|---|
| `engine-windows` | Toda la suite del motor sobre Windows real, incluidas `tests/python/windows/`: Credential Manager, `machine_id` estable con ≥ 3 componentes, archivo bloqueado, Papelera, PowerShell y `.bat` con acentos, cp850, y Tesseract incluido **leyendo una factura** generada con System.Drawing |
| `rust` | `cargo clippy -D warnings` en Windows |
| `package-windows` (main o a mano) | Nuitka + `--self-test` del binario → Tauri → Inno Setup → `scripts/ci/smoke_install.ps1`: instalación silenciosa, icono, motor instalado sin Python, la app lanza el motor como hijo, crea su BD, **matar la app no deja motor huérfano (< 10 s)**, desinstalación limpia (archivos, `Run`, procesos), datos conservados → E2E con WebdriverIO |

Tesseract se prepara con `scripts/fetch_vendor.ps1`: versión 5.4.0 y `tessdata_fast` fijados por SHA256, extraído con 7-Zip sin instalarlo, solo `tesseract.exe` + sus 26 DLL (121 MB → ~28 MB comprimidos).

## 11. Revisión de seguridad y blindaje

Revisión completa del repositorio. Lo que se encontró y cómo queda:

- **Guardar reglas peligrosas sin confirmación nativa.** Solo la interfaz avisaba. Ahora `save_rule` (Rust) pide al motor `rules.review_risk`, que devuelve los pasos con riesgo nuevos o cambiados (mover, renombrar, borrar o sobrescribir archivos; ejecutar scripts; SQLite en modo escritura), y muestra un diálogo de Windows antes de guardar. Si el paso no cambia, no vuelve a preguntar.
- **Inyección por variables.** `{{trigger.file.name}}` viene del nombre de un archivo que cualquiera puede dejar en una carpeta compartida. El manifiesto marca los campos con `x-no-template` (SQL, ruta del script, servidor SMTP) o `x-template: "path-only"` (URL: variables solo tras el dominio, para que un token no se mande a otro servidor). El motor lo comprueba al guardar y otra vez al ejecutar; el editor oculta el selector de variables en esos campos y avisa antes de guardar.
- **ReDoS en la condición «coincide con».** Patrones de más de 200 caracteres, grupos repetidos que contienen repeticiones o alternativas, y referencias `\1` se rechazan al guardar y nunca se evalúan; el texto se corta a 2000 caracteres.
- **Atajos de teclado.** Deben llevar Ctrl, Alt o Win y una sola tecla (letra, número o F1–F24); se rechazan los del sistema (Ctrl+C/V/X/Z, Alt+F4, Win+L…) y el de la propia app.
- **Bucles con «Llega un archivo».** No se puede vigilar la carpeta de datos ni la de instalación (ni una carpeta superior si la vigilancia es recursiva).
- **Tareas de fondo frágiles.** La purga del historial y la comprobación de la licencia morían para siempre tras un error puntual (p. ej. base de datos bloqueada). Ahora registran el error y siguen.
- **Secretos.** Mínimo 4 caracteres en Rust, motor e interfaz (por debajo el redactor no puede ocultarlos). El redactor oculta también las formas URL, base64 y JSON del valor.
- **Prueba de 14 días (S-10).** La fecha se copia en `HKCU\Software\SuperIFTTT\TrialStartedAt`; gana la más antigua y cada copia repara a la otra. El desinstalador no la borra. Las pruebas automáticas la desactivan con `SUPERIFTTT_TEST_NO_TRIAL_MARKER=1`, que el ejecutable compilado ignora.
- **Ajustes.** El motor valida también el valor (no solo la clave), por si algo llega sin pasar por Rust. `query_logs` valida `executionId`.
- **CI y repositorio.** `permissions: contents: read`; todas las acciones fijadas por SHA; `persist-credentials: false`; Dependabot semanal (acciones, npm, pip, cargo); `SECURITY.md` con avisos privados.

Revisado sin hallazgos: CSP y capacidades de Tauri, lista blanca de comandos, SQL siempre parametrizado (también los `LIKE`), la interfaz no usa `{@html}`, `innerHTML` ni `eval`, la política de rutas de los plugins, y la clave privada de licencias fuera del repositorio.

## Verificación realizada en esta entrega

| Comprobación | Resultado |
|---|---|
| `pytest` (unitarias + integración, motor como proceso real, plugins contra archivos/SQLite/procesos/SMTP con TLS reales) | **242** ✅ en Linux; en el CI de Windows corren además las de `tests/python/windows/` (W-01…W-09) |
| `ruff check` (motor, pruebas, emisor de licencias) | limpio ✅ |
| `python -m superifttt --self-test` | todo OK ✅ |
| Emisor de licencias → `LicenseManager` (ida y vuelta real Ed25519) | ✅ (en las pruebas de licencias) |
| `svelte-check` | 0 errores, 0 avisos ✅ |
| `vitest` (modelo del editor, lógica de pantallas, design-lint) | **80/80** ✅ |
| Tipos de las pruebas E2E (`pnpm check:e2e`) | ✅ |
| Playwright, UI en modo mock (editor, temas, 4 pantallas, 960 px, formularios de los 7 plugins) | **12/12** ✅ |
| `cargo check` Linux y `cargo clippy -D warnings` para `x86_64-pc-windows-msvc` | sin avisos ✅; `cargo test` 2/2 (mensaje de confirmación) |
| Inno Setup / Nuitka / instalación real / E2E WebdriverIO | En el CI de Windows: el motor compilado con Nuitka pasa su `--self-test`; instalador, instalación real y E2E en curso |
| Credential Manager, watchdog por HANDLE, `machine_id` por CIM, Tesseract real, Papelera, PowerShell/.bat | ✅ en el CI de Windows (`tests/python/windows/`) |
