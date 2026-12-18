// Capa Rust delgada: ventana, bandeja, atajos globales, diálogos, notificaciones
// y supervisión del sidecar. Toda la lógica de negocio vive en el motor Python.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod sidecar;

use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};

use tauri::{
    menu::{MenuBuilder, MenuItem, MenuItemBuilder},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, RunEvent, WindowEvent, Wry,
};
use tauri_plugin_autostart::MacosLauncher;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

use crate::sidecar::SidecarManager;

pub const MAIN_WINDOW: &str = "main";
/// Atajo global fijo de la app: mostrar/ocultar la ventana principal.
const TOGGLE_WINDOW_SHORTCUT: &str = "Ctrl+Alt+Space";
/// Argumento que añade el autoarranque de Windows: arrancar directamente en bandeja.
const ARG_MINIMIZED: &str = "--minimized";

/// Estado de la bandeja: el elemento "Pausar/Reanudar" cambia de texto.
pub struct TrayState {
    pause_item: MenuItem<Wry>,
    paused: AtomicBool,
}

fn main() {
    let start_minimized = std::env::args().any(|a| a == ARG_MINIMIZED);

    let app = tauri::Builder::default()
        // Debe ser el PRIMER plugin: si ya hay una instancia, esta le pasa el
        // control (mostrar ventana) y sale sin lanzar un segundo sidecar.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            show_main_window(app);
        }))
        .plugin(
            tauri_plugin_log::Builder::new()
                .level(log::LevelFilter::Info)
                .max_file_size(5 * 1024 * 1024)
                .build(),
        )
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec![ARG_MINIMIZED]),
        ))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state == ShortcutState::Pressed {
                        commands::on_global_shortcut(app, shortcut);
                    }
                })
                .build(),
        )
        .manage(Arc::new(SidecarManager::new()))
        .manage(commands::HotkeyState::default())
        .manage(commands::ConfirmGate::default())
        .setup(move |app| {
            let handle = app.handle().clone();
            create_main_window(&handle)?;
            build_tray(&handle)?;
            register_app_shortcut(&handle);
            sidecar::start(handle.clone());
            if !start_minimized {
                show_main_window(&handle);
            }
            Ok(())
        })
        // Cerrar ventana = ocultar a bandeja. El motor sigue corriendo.
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == MAIN_WINDOW {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_engine_status,
            commands::restart_engine,
            commands::list_rules,
            commands::get_rule,
            commands::save_rule,
            commands::delete_rule,
            commands::set_rule_enabled,
            commands::run_rule_now,
            commands::set_paused,
            commands::list_executions,
            commands::get_execution,
            commands::query_logs,
            commands::list_plugins,
            commands::get_settings,
            commands::set_setting,
            commands::get_license_status,
            commands::activate_license,
            commands::get_machine_code,
            commands::list_secret_refs,
            commands::set_secret,
            commands::delete_secret,
            commands::pick_path,
        ])
        .build(tauri::generate_context!())
        .expect("error al construir Super IFTTT Local");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            // Último recurso: si salimos por un camino que no pasó por "Salir"
            // de la bandeja. El Job Object de Windows garantiza además que el
            // sidecar muere con este proceso aunque esto no llegue a ejecutarse.
            app.state::<Arc<SidecarManager>>().kill_now();
        }
    });
}

/// La ventana se crea aquí y no desde tauri.conf.json ("create": false) por una sola razón:
/// wry pasa siempre sus propios argumentos a WebView2, y eso anula la variable estándar
/// WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS. Las pruebas E2E (msedgedriver) la usan para
/// abrir el puerto de depuración. Se respetan los valores por defecto de wry y se añaden
/// los de la variable, como haría WebView2 sin Tauri.
fn create_main_window(app: &AppHandle) -> tauri::Result<()> {
    let cfg = app
        .config()
        .app
        .windows
        .iter()
        .find(|w| w.label == MAIN_WINDOW)
        .cloned()
        .expect("tauri.conf.json debe declarar la ventana principal");
    #[allow(unused_mut)]
    let mut builder = tauri::WebviewWindowBuilder::from_config(app, &cfg)?;
    #[cfg(windows)]
    if let Ok(extra) = std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS") {
        let extra = extra.trim();
        if !extra.is_empty() {
            const WRY_DEFAULTS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection";
            builder = builder.additional_browser_args(&format!("{WRY_DEFAULTS} {extra}"));
        }
    }
    builder.build()?;
    Ok(())
}

pub fn show_main_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(MAIN_WINDOW) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn toggle_main_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(MAIN_WINDOW) {
        if w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false) {
            let _ = w.hide();
        } else {
            show_main_window(app);
        }
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    // SUPUESTO: textos de bandeja en español fijo en el MVP; en v1 se
    // reconstruye el menú al cambiar ui_language.
    let open = MenuItemBuilder::with_id("open", "Abrir Super IFTTT").build(app)?;
    let pause = MenuItemBuilder::with_id("pause_all", "Pausar todas las reglas").build(app)?;
    let quit = MenuItemBuilder::with_id("quit", "Salir").build(app)?;
    let menu = MenuBuilder::new(app)
        .items(&[&open, &pause])
        .separator()
        .item(&quit)
        .build()?;

    app.manage(TrayState {
        pause_item: pause,
        paused: AtomicBool::new(false),
    });

    TrayIconBuilder::with_id("main-tray")
        .icon(
            app.default_window_icon()
                .cloned()
                .expect("falta el icono por defecto en tauri.conf.json"),
        )
        .tooltip("Super IFTTT Local")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show_main_window(app),
            "pause_all" => {
                let app = app.clone();
                tauri::async_runtime::spawn(async move { toggle_pause_all(&app).await });
            }
            "quit" => {
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    app.state::<Arc<SidecarManager>>().shutdown().await;
                    app.exit(0);
                });
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main_window(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

pub async fn toggle_pause_all(app: &AppHandle) {
    let tray = app.state::<TrayState>();
    let want_paused = !tray.paused.load(Ordering::SeqCst);
    if let Err(e) = commands::apply_paused(app, want_paused).await {
        log::warn!("no se pudo cambiar la pausa global: {e:?}");
    }
}

/// Llamado por commands::apply_paused cuando el motor confirma el cambio.
pub fn reflect_paused_in_tray(app: &AppHandle, paused: bool) {
    let tray = app.state::<TrayState>();
    tray.paused.store(paused, Ordering::SeqCst);
    let label = if paused {
        "Reanudar todas las reglas"
    } else {
        "Pausar todas las reglas"
    };
    let _ = tray.pause_item.set_text(label);
}

fn register_app_shortcut(app: &AppHandle) {
    let shortcut: Shortcut = match TOGGLE_WINDOW_SHORTCUT.parse() {
        Ok(s) => s,
        Err(e) => {
            log::error!("atajo de la app inválido: {e}");
            return;
        }
    };
    // Si otra aplicación ya tiene el atajo, seguimos sin él (no es fatal).
    match app.global_shortcut().register(shortcut) {
        Ok(()) => commands::set_app_toggle_shortcut(app, shortcut.id()),
        Err(e) => log::warn!("no se pudo registrar {TOGGLE_WINDOW_SHORTCUT}: {e}"),
    }
}

/// Usado desde commands::on_global_shortcut.
pub fn handle_app_toggle(app: &AppHandle) {
    toggle_main_window(app);
}
