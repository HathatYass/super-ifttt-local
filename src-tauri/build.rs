// Lista blanca de comandos IPC. Al declararlos aquí, Tauri deja de permitir
// "todos los comandos registrados" y exige un permiso `allow-<comando>` en
// capabilities/main.json. Un comando que no esté en las dos listas no se puede
// invocar desde la webview aunque esté en generate_handler!.
const COMMANDS: &[&str] = &[
    "get_engine_status",
    "restart_engine",
    "list_rules",
    "get_rule",
    "save_rule",
    "delete_rule",
    "set_rule_enabled",
    "run_rule_now",
    "set_paused",
    "list_executions",
    "get_execution",
    "query_logs",
    "list_plugins",
    "get_settings",
    "set_setting",
    "get_license_status",
    "activate_license",
    "get_machine_code",
    "list_secret_refs",
    "set_secret",
    "delete_secret",
    "pick_path",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("fallo en tauri_build");
}
