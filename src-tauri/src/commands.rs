//! Comandos IPC expuestos a la webview.
//!
//! Reglas:
//!  - Solo los comandos de build.rs + capabilities/main.json son invocables.
//!  - Validación en DOS capas: aquí forma/tamaño/listas blancas (barato, antes
//!    de cruzar al motor); en Python, validación semántica con JSON Schema.
//!  - Los argumentos struct usan deny_unknown_fields.
//!  - Las acciones destructivas muestran un diálogo NATIVO desde Rust: una
//!    webview comprometida no puede saltarse la confirmación.

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_autostart::ManagerExt as _;
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut};
use tokio::sync::oneshot;

use crate::sidecar::{EngineStatus, SidecarError, SidecarManager, DEFAULT_TIMEOUT};

type Sidecar<'a> = State<'a, Arc<SidecarManager>>;

const MAX_RULE_JSON_BYTES: usize = 256 * 1024;
const MAX_SECRET_BYTES: usize = 8 * 1024;
const MAX_JWT_BYTES: usize = 8 * 1024;
const MAX_RULE_HOTKEYS: usize = 50;
const RUN_NOW_TIMEOUT: Duration = Duration::from_secs(5); // solo encola

// ───────────────────────────── errores ─────────────────────────────

/// Error serializado hacia el frontend: { code, message, details? }.
/// `details` reenvía el `data` del motor, p. ej. {"errors": ["actions/a1/url: ..."]},
/// que el editor usa para marcar cada campo.
#[derive(Debug, Serialize)]
pub struct AppError {
    code: &'static str,
    message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    details: Option<Value>,
}

impl AppError {
    fn validation(msg: impl Into<String>) -> Self {
        Self { code: "VALIDATION", message: msg.into(), details: None }
    }
    fn cancelled() -> Self {
        Self { code: "CANCELLED", message: "Operación cancelada por el usuario".into(), details: None }
    }
}

impl From<SidecarError> for AppError {
    fn from(e: SidecarError) -> Self {
        let code = match &e {
            SidecarError::NotRunning => "ENGINE_DOWN",
            SidecarError::Timeout => "ENGINE_TIMEOUT",
            SidecarError::Crashed => "ENGINE_CRASHED",
            // Rango de aplicación definido en rpc_transport.py
            SidecarError::Rpc { code: -32602, .. } | SidecarError::Rpc { code: -32001, .. } => "VALIDATION",
            SidecarError::Rpc { code: -32004, .. } => "NOT_FOUND",
            SidecarError::Rpc { code: -32009, .. } => "CONFLICT",
            SidecarError::Rpc { code: -32010, .. } => "LICENSE_LIMIT",
            SidecarError::Rpc { code: -32011, .. } => "READ_ONLY",
            _ => "ENGINE_ERROR",
        };
        let (message, details) = match e {
            SidecarError::Rpc { message, data, .. } => (message, data),
            other => (other.to_string(), None),
        };
        Self { code, message, details }
    }
}

type CmdResult<T = Value> = Result<T, AppError>;

// ─────────────────────────── validación ───────────────────────────

fn require_uuid(field: &str, v: &str) -> CmdResult<()> {
    // Formato canónico: minúsculas con guiones (36 caracteres).
    match uuid::Uuid::parse_str(v) {
        Ok(u) if u.hyphenated().to_string() == v => Ok(()),
        _ => Err(AppError::validation(format!("{field}: UUID inválido"))),
    }
}

fn require_len(field: &str, v: &str, min: usize, max: usize) -> CmdResult<()> {
    let n = v.chars().count();
    if n < min || n > max {
        return Err(AppError::validation(format!("{field}: longitud {n} fuera de [{min}, {max}]")));
    }
    Ok(())
}

fn require_one_of(field: &str, v: &str, allowed: &[&str]) -> CmdResult<()> {
    if allowed.contains(&v) {
        Ok(())
    } else {
        Err(AppError::validation(format!("{field}: valor no permitido")))
    }
}

fn require_range(field: &str, v: i64, min: i64, max: i64) -> CmdResult<()> {
    if v < min || v > max {
        return Err(AppError::validation(format!("{field}: {v} fuera de [{min}, {max}]")));
    }
    Ok(())
}

/// secret://<tipo>/<nombre>  — mismo patrón que secret_resolver.py
fn require_secret_ref(v: &str) -> CmdResult<()> {
    let rest = v
        .strip_prefix("secret://")
        .ok_or_else(|| AppError::validation("ref: debe empezar por secret://"))?;
    let (kind, name) = rest
        .split_once('/')
        .ok_or_else(|| AppError::validation("ref: formato secret://tipo/nombre"))?;
    let ok_kind = (1..=32).contains(&kind.len())
        && kind.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' || b == b'-');
    let ok_name = (1..=64).contains(&name.len())
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'_' | b'-' | b'.'));
    if ok_kind && ok_name {
        Ok(())
    } else {
        Err(AppError::validation("ref: caracteres no permitidos"))
    }
}

async fn confirm_destructive(app: &AppHandle, title: &str, message: &str) -> bool {
    confirm_native(app, title, message, "Eliminar").await
}

async fn confirm_native(app: &AppHandle, title: &str, message: &str, ok_label: &str) -> bool {
    let (tx, rx) = oneshot::channel();
    app.dialog()
        .message(message)
        .title(title)
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom(ok_label.into(), "Cancelar".into()))
        .show(move |ok| {
            let _ = tx.send(ok);
        });
    rx.await.unwrap_or(false)
}

/// Serializa las confirmaciones: nunca dos diálogos destructivos a la vez.
#[derive(Default)]
pub struct ConfirmGate(tokio::sync::Mutex<()>);

// ───────────────────────────── motor ─────────────────────────────

#[tauri::command]
pub fn get_engine_status(sidecar: Sidecar<'_>) -> EngineStatus {
    sidecar.status()
}

#[tauri::command]
pub fn restart_engine(app: AppHandle, sidecar: Sidecar<'_>) -> CmdResult<()> {
    match sidecar.status() {
        EngineStatus::Failed { .. } | EngineStatus::Stopped => {
            crate::sidecar::spawn_supervisor(app);
            Ok(())
        }
        _ => Err(AppError::validation("el motor no está detenido")),
    }
}

#[tauri::command]
pub async fn set_paused(app: AppHandle, paused: bool) -> CmdResult<()> {
    apply_paused(&app, paused).await
}

pub async fn apply_paused(app: &AppHandle, paused: bool) -> CmdResult<()> {
    let sidecar = app.state::<Arc<SidecarManager>>();
    sidecar
        .call("engine.set_paused", json!({ "paused": paused }), DEFAULT_TIMEOUT)
        .await?;
    crate::reflect_paused_in_tray(app, paused);
    Ok(())
}

// ───────────────────────────── reglas ─────────────────────────────

#[tauri::command]
pub async fn list_rules(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar.call("rules.list", json!({}), DEFAULT_TIMEOUT).await?)
}

#[tauri::command]
pub async fn get_rule(sidecar: Sidecar<'_>, id: String) -> CmdResult {
    require_uuid("id", &id)?;
    Ok(sidecar.call("rules.get", json!({ "id": id }), DEFAULT_TIMEOUT).await?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct SaveRuleArgs {
    /// None = regla nueva (el motor genera el UUID).
    id: Option<String>,
    name: String,
    #[serde(default)]
    description: String,
    /// Bloque Cuándo→Si→Entonces. Validación semántica en el motor.
    definition: Value,
    /// Control de concurrencia optimista (None en reglas nuevas).
    expected_revision: Option<i64>,
}

#[tauri::command]
pub async fn save_rule(
    app: AppHandle,
    sidecar: Sidecar<'_>,
    gate: State<'_, ConfirmGate>,
    args: SaveRuleArgs,
) -> CmdResult {
    if let Some(id) = &args.id {
        require_uuid("id", id)?;
    }
    require_len("name", args.name.trim(), 1, 120)?;
    require_len("description", &args.description, 0, 2000)?;
    if !args.definition.is_object() {
        return Err(AppError::validation("definition: debe ser un objeto"));
    }
    let size = serde_json::to_vec(&args.definition).map(|v| v.len()).unwrap_or(usize::MAX);
    if size > MAX_RULE_JSON_BYTES {
        return Err(AppError::validation("definition: supera 256 KB"));
    }
    if let Some(rev) = args.expected_revision {
        require_range("expectedRevision", rev, 1, i64::MAX)?;
    }
    // Acciones que borran o mueven archivos, ejecutan scripts o escriben en bases de datos:
    // si son nuevas o han cambiado, confirmación nativa. La interfaz web no puede saltársela.
    let _guard = gate.0.lock().await;
    let review = sidecar
        .call(
            "rules.review_risk",
            json!({ "id": args.id, "definition": args.definition }),
            DEFAULT_TIMEOUT,
        )
        .await?;
    if let Some(msg) = risk_message(args.name.trim(), &review) {
        if !confirm_native(&app, "Confirmar acciones con riesgo", &msg, "Guardar").await {
            return Err(AppError::cancelled());
        }
    }
    let params = json!({
        "id": args.id,
        "name": args.name.trim(),
        "description": args.description,
        "definition": args.definition,
        "expected_revision": args.expected_revision,
    });
    Ok(sidecar.call("rules.save", params, DEFAULT_TIMEOUT).await?)
}

/// Texto del diálogo a partir de la respuesta de `rules.review_risk`; `None` si no hay riesgo.
fn risk_message(rule_name: &str, review: &Value) -> Option<String> {
    let items = review.get("risky")?.as_array()?;
    if items.is_empty() {
        return None;
    }
    let mut lines = Vec::new();
    for it in items.iter().take(8) {
        let name = it.get("name").and_then(Value::as_str).unwrap_or("acción");
        let summary: String = it
            .get("summary")
            .and_then(Value::as_str)
            .unwrap_or("")
            .chars()
            .filter(|c| !c.is_control())
            .take(160)
            .collect();
        lines.push(if summary.is_empty() {
            format!("• {name}")
        } else {
            format!("• {name}: {summary}")
        });
    }
    if items.len() > 8 {
        lines.push(format!("• … y {} más", items.len() - 8));
    }
    let rule: String = rule_name.chars().filter(|c| !c.is_control()).take(120).collect();
    Some(format!(
        "La regla «{rule}» hará cambios que no se deshacen solos:\n\n{}\n\n\
         Se ejecutarán sin preguntar cada vez que se cumpla la regla. ¿Guardar?",
        lines.join("\n")
    ))
}

#[tauri::command]
pub async fn delete_rule(
    app: AppHandle,
    sidecar: Sidecar<'_>,
    gate: State<'_, ConfirmGate>,
    id: String,
) -> CmdResult {
    require_uuid("id", &id)?;
    let _guard = gate.0.lock().await;
    let rule = sidecar.call("rules.get", json!({ "id": id }), DEFAULT_TIMEOUT).await?;
    let name = rule.get("name").and_then(Value::as_str).unwrap_or("(sin nombre)");
    let msg = format!("¿Eliminar la regla «{name}»?\n\nEl historial de ejecuciones se conserva.");
    if !confirm_destructive(&app, "Eliminar regla", &msg).await {
        return Err(AppError::cancelled());
    }
    Ok(sidecar.call("rules.delete", json!({ "id": id }), DEFAULT_TIMEOUT).await?)
}

#[tauri::command]
pub async fn set_rule_enabled(sidecar: Sidecar<'_>, id: String, enabled: bool) -> CmdResult {
    require_uuid("id", &id)?;
    Ok(sidecar
        .call("rules.set_enabled", json!({ "id": id, "enabled": enabled }), DEFAULT_TIMEOUT)
        .await?)
}

/// Encola una ejecución manual; devuelve { execution_id }. El progreso llega
/// por el evento engine://execution.
#[tauri::command]
pub async fn run_rule_now(sidecar: Sidecar<'_>, id: String) -> CmdResult {
    require_uuid("id", &id)?;
    Ok(sidecar.call("rules.run_now", json!({ "id": id }), RUN_NOW_TIMEOUT).await?)
}

// ─────────────────────── historial y logs ───────────────────────

const EXEC_STATUSES: &[&str] = &[
    "queued", "running", "success", "failed", "timeout", "skipped", "cancelled",
];

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct ListExecutionsArgs {
    rule_id: Option<String>,
    status: Option<String>,
    before_id: Option<i64>,
    limit: Option<i64>,
}

#[tauri::command]
pub async fn list_executions(sidecar: Sidecar<'_>, args: ListExecutionsArgs) -> CmdResult {
    if let Some(r) = &args.rule_id {
        require_uuid("ruleId", r)?;
    }
    if let Some(s) = &args.status {
        require_one_of("status", s, EXEC_STATUSES)?;
    }
    if let Some(b) = args.before_id {
        require_range("beforeId", b, 1, i64::MAX)?;
    }
    let limit = args.limit.unwrap_or(100);
    require_range("limit", limit, 1, 500)?;
    Ok(sidecar
        .call(
            "executions.list",
            json!({ "rule_id": args.rule_id, "status": args.status,
                    "before_id": args.before_id, "limit": limit }),
            DEFAULT_TIMEOUT,
        )
        .await?)
}

#[tauri::command]
pub async fn get_execution(sidecar: Sidecar<'_>, id: i64) -> CmdResult {
    require_range("id", id, 1, i64::MAX)?;
    Ok(sidecar.call("executions.get", json!({ "id": id }), DEFAULT_TIMEOUT).await?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct LogQueryArgs {
    since_ms: Option<i64>,
    until_ms: Option<i64>,
    /// Nivel mínimo: debug | info | warning | error | critical
    min_level: Option<String>,
    rule_id: Option<String>,
    execution_id: Option<i64>,
    text: Option<String>,
    limit: Option<i64>,
}

#[tauri::command]
pub async fn query_logs(sidecar: Sidecar<'_>, args: LogQueryArgs) -> CmdResult {
    if let Some(l) = &args.min_level {
        require_one_of("minLevel", l, &["debug", "info", "warning", "error", "critical"])?;
    }
    if let Some(r) = &args.rule_id {
        require_uuid("ruleId", r)?;
    }
    if let Some(t) = &args.text {
        require_len("text", t, 1, 200)?;
    }
    if let Some(e) = args.execution_id {
        require_range("executionId", e, 1, i64::MAX)?;
    }
    if let (Some(s), Some(u)) = (args.since_ms, args.until_ms) {
        if s > u {
            return Err(AppError::validation("sinceMs > untilMs"));
        }
    }
    let limit = args.limit.unwrap_or(500);
    require_range("limit", limit, 1, 2000)?;
    Ok(sidecar
        .call(
            "logs.query",
            json!({ "since_ms": args.since_ms, "until_ms": args.until_ms,
                    "min_level": args.min_level, "rule_id": args.rule_id,
                    "execution_id": args.execution_id, "text": args.text, "limit": limit }),
            DEFAULT_TIMEOUT,
        )
        .await?)
}

#[tauri::command]
pub async fn list_plugins(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar.call("plugins.list", json!({}), DEFAULT_TIMEOUT).await?)
}

// ──────────────────────────── ajustes ────────────────────────────

#[tauri::command]
pub async fn get_settings(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar.call("settings.get", json!({}), DEFAULT_TIMEOUT).await?)
}

/// Lista blanca de claves editables desde la UI. Las claves de licencia
/// (license_*, trial_*) NO están: solo las toca el motor.
#[tauri::command]
pub async fn set_setting(app: AppHandle, sidecar: Sidecar<'_>, key: String, value: Value) -> CmdResult {
    match key.as_str() {
        "ui_theme" => require_one_of(&key, value.as_str().unwrap_or(""), &["office", "hacker"])?,
        "ui_language" => require_one_of(&key, value.as_str().unwrap_or(""), &["es", "en"])?,
        "engine_max_concurrency" => require_range(&key, value.as_i64().unwrap_or(0), 1, 32)?,
        "logs_retention_days" => require_range(&key, value.as_i64().unwrap_or(0), 1, 365)?,
        "app_autostart" => {
            let on = value
                .as_bool()
                .ok_or_else(|| AppError::validation("app_autostart: booleano"))?;
            let al = app.autolaunch();
            let r = if on { al.enable() } else { al.disable() };
            r.map_err(|e| AppError::validation(format!("autoarranque: {e}")))?;
        }
        _ => return Err(AppError::validation("clave de ajuste no permitida")),
    }
    Ok(sidecar
        .call("settings.set", json!({ "key": key, "value": value }), DEFAULT_TIMEOUT)
        .await?)
}

// ──────────────────────────── licencia ────────────────────────────

#[tauri::command]
pub async fn get_license_status(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar.call("license.status", json!({}), DEFAULT_TIMEOUT).await?)
}

#[tauri::command]
pub async fn activate_license(sidecar: Sidecar<'_>, token: String) -> CmdResult {
    let token = token.trim();
    // JWT compacto: base64url.base64url.base64url
    let well_formed = token.len() <= MAX_JWT_BYTES
        && token.split('.').count() == 3
        && token
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'));
    if !well_formed {
        return Err(AppError::validation("clave de licencia con formato inválido"));
    }
    Ok(sidecar
        .call("license.activate", json!({ "token": token }), DEFAULT_TIMEOUT)
        .await?)
}

/// "Código de equipo" que el cliente envía al vendedor para emitir la licencia.
#[tauri::command]
pub async fn get_machine_code(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar
        .call("license.machine_code", json!({}), Duration::from_secs(30))
        .await?)
}

// ──────────────────────────── secretos ────────────────────────────

#[tauri::command]
pub async fn list_secret_refs(sidecar: Sidecar<'_>) -> CmdResult {
    Ok(sidecar.call("secrets.list", json!({}), DEFAULT_TIMEOUT).await?)
}

/// El valor viaja webview → Rust → (pipe local) → motor → Windows Credential
/// Manager. Nunca se escribe en SQLite, YAML ni logs, y nunca se devuelve.
#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct SetSecretArgs {
    reference: String,
    kind: String,
    label: String,
    value: String,
}

#[tauri::command]
pub async fn set_secret(sidecar: Sidecar<'_>, args: SetSecretArgs) -> CmdResult {
    require_secret_ref(&args.reference)?;
    require_one_of("kind", &args.kind, &["smtp", "http", "sqlite", "generic"])?;
    require_len("label", &args.label, 1, 80)?;
    // Mínimo 4 caracteres: por debajo, el motor no podría ocultarlo en los registros.
    if args.value.chars().count() < 4 || args.value.len() > MAX_SECRET_BYTES {
        return Err(AppError::validation("value: menos de 4 caracteres o mayor de 8 KB"));
    }
    Ok(sidecar
        .call(
            "secrets.set",
            json!({ "ref": args.reference, "kind": args.kind,
                    "label": args.label, "value": args.value }),
            DEFAULT_TIMEOUT,
        )
        .await?)
}

#[tauri::command]
pub async fn delete_secret(
    app: AppHandle,
    sidecar: Sidecar<'_>,
    gate: State<'_, ConfirmGate>,
    reference: String,
) -> CmdResult {
    require_secret_ref(&reference)?;
    let _guard = gate.0.lock().await;
    let msg = format!(
        "¿Eliminar el secreto {reference} del Administrador de credenciales?\n\n\
         Las reglas que lo usan dejarán de funcionar."
    );
    if !confirm_destructive(&app, "Eliminar secreto", &msg).await {
        return Err(AppError::cancelled());
    }
    Ok(sidecar
        .call("secrets.delete", json!({ "ref": reference }), DEFAULT_TIMEOUT)
        .await?)
}

// ────────────────────────── diálogo de archivo ──────────────────────────

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FileFilter {
    name: String,
    extensions: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct PickPathArgs {
    /// "file" | "folder"
    kind: String,
    title: Option<String>,
    #[serde(default)]
    filters: Vec<FileFilter>,
}

/// Devuelve la ruta elegida o null si el usuario cancela.
#[tauri::command]
pub async fn pick_path(app: AppHandle, args: PickPathArgs) -> CmdResult<Option<String>> {
    require_one_of("kind", &args.kind, &["file", "folder"])?;
    if args.filters.len() > 10 {
        return Err(AppError::validation("filters: máximo 10"));
    }
    let mut dialog = app.dialog().file();
    if let Some(t) = &args.title {
        require_len("title", t, 1, 120)?;
        dialog = dialog.set_title(t);
    }
    for f in &args.filters {
        require_len("filter.name", &f.name, 1, 40)?;
        let ok = !f.extensions.is_empty()
            && f.extensions.len() <= 20
            && f.extensions
                .iter()
                .all(|e| (1..=10).contains(&e.len()) && e.bytes().all(|b| b.is_ascii_alphanumeric()));
        if !ok {
            return Err(AppError::validation("filter.extensions inválidas"));
        }
        let exts: Vec<&str> = f.extensions.iter().map(String::as_str).collect();
        dialog = dialog.add_filter(&f.name, &exts);
    }
    let (tx, rx) = oneshot::channel();
    if args.kind == "folder" {
        dialog.pick_folder(move |p| {
            let _ = tx.send(p.map(|p| p.to_string()));
        });
    } else {
        dialog.pick_file(move |p| {
            let _ = tx.send(p.map(|p| p.to_string()));
        });
    }
    Ok(rx.await.unwrap_or(None))
}

// ──────────────────────────── atajos globales ────────────────────────────

#[derive(Default)]
pub struct HotkeyState {
    app_toggle_id: Mutex<Option<u32>>,
    /// id del Shortcut → acelerador tal como lo devolvió el motor
    rule_hotkeys: Mutex<HashMap<u32, String>>,
}

pub fn set_app_toggle_shortcut(app: &AppHandle, id: u32) {
    *app.state::<HotkeyState>().app_toggle_id.lock().unwrap() = Some(id);
}

pub fn on_global_shortcut(app: &AppHandle, shortcut: &Shortcut) {
    let state = app.state::<HotkeyState>();
    if *state.app_toggle_id.lock().unwrap() == Some(shortcut.id()) {
        crate::handle_app_toggle(app);
        return;
    }
    let accel = state.rule_hotkeys.lock().unwrap().get(&shortcut.id()).cloned();
    if let Some(accelerator) = accel {
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            let sidecar = app.state::<Arc<SidecarManager>>();
            if let Err(e) = sidecar
                .call("trigger.hotkey", json!({ "accelerator": accelerator }), DEFAULT_TIMEOUT)
                .await
            {
                log::warn!("trigger.hotkey falló: {e}");
            }
        });
    }
}

/// Pide al motor los aceleradores de las reglas activas con disparador
/// "hotkey" y los registra. Se llama en engine.ready y en hotkeys.changed.
pub async fn sync_rule_hotkeys(app: &AppHandle) -> CmdResult<()> {
    let sidecar = app.state::<Arc<SidecarManager>>();
    let res = sidecar.call("hotkeys.list", json!({}), DEFAULT_TIMEOUT).await?;
    let wanted: Vec<String> = res
        .get("accelerators")
        .cloned()
        .map(serde_json::from_value)
        .transpose()
        .map_err(|e| AppError::validation(format!("hotkeys.list: {e}")))?
        .unwrap_or_default();

    let gs = app.global_shortcut();
    let state = app.state::<HotkeyState>();
    let mut map = state.rule_hotkeys.lock().unwrap();
    for (_, accel) in map.drain() {
        if let Ok(s) = accel.parse::<Shortcut>() {
            let _ = gs.unregister(s);
        }
    }
    for accel in wanted.into_iter().take(MAX_RULE_HOTKEYS) {
        match accel.parse::<Shortcut>() {
            Ok(s) => match gs.register(s) {
                Ok(()) => {
                    map.insert(s.id(), accel);
                }
                Err(e) => log::warn!("atajo {accel} ocupado por otra aplicación: {e}"),
            },
            Err(e) => log::warn!("atajo {accel} inválido: {e}"),
        }
    }
    Ok(())
}

// ──────────────────────────── autoarranque ────────────────────────────

/// Alinea la clave HKCU\...\Run con settings.app_autostart (fuente de verdad: el motor).
/// Se llama en engine.ready: así el PRIMER arranque tras instalar ya deja activado el
/// autoarranque (valor semilla true) sin que el instalador escriba en el registro (S-02).
pub async fn sync_autostart(app: &AppHandle) -> CmdResult<()> {
    let sidecar = app.state::<Arc<SidecarManager>>();
    let res = sidecar.call("settings.get", json!({}), DEFAULT_TIMEOUT).await?;
    let wanted = res
        .pointer("/settings/app_autostart")
        .and_then(Value::as_bool)
        .unwrap_or(true);
    let al = app.autolaunch();
    let current = al.is_enabled().unwrap_or(false);
    if wanted != current {
        let r = if wanted { al.enable() } else { al.disable() };
        r.map_err(|e| AppError::validation(format!("autoarranque: {e}")))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn risk_message_only_when_risky() {
        assert!(risk_message("R", &json!({ "risky": [] })).is_none());
        assert!(risk_message("R", &json!({})).is_none());
        let review = json!({ "risky": [
            { "name": "Ejecutar script", "summary": "ejecuta C:\\s\\x.ps1\u{7}" }
        ]});
        let msg = risk_message("Copia\nnoche", &review).unwrap();
        assert!(msg.contains("«Copianoche»"));
        assert!(msg.contains("• Ejecutar script: ejecuta C:\\s\\x.ps1\n"));
        assert!(!msg.contains('\u{7}'));
    }

    #[test]
    fn risk_message_caps_the_list() {
        let items: Vec<Value> = (0..12).map(|i| json!({ "name": format!("A{i}") })).collect();
        let msg = risk_message("R", &json!({ "risky": items })).unwrap();
        assert!(msg.contains("• A7") && !msg.contains("• A8") && msg.contains("… y 4 más"));
    }
}
