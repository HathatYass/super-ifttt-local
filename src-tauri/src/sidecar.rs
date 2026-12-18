//! Supervisión del motor Python (sidecar) y cliente JSON-RPC 2.0 sobre stdin/stdout.
//!
//! Protocolo: NDJSON, un mensaje JSON-RPC por línea, UTF-8.
//!   Rust → Python: peticiones (con `id`).
//!   Python → Rust: respuestas (con `id`) y notificaciones (sin `id`).
//! stdout del motor es EXCLUSIVO del protocolo; sus logs van a stderr/archivo.
//!
//! Garantías de ciclo de vida ("nada de sidecar huérfano"):
//!   1. Windows Job Object con KILL_ON_JOB_CLOSE: si este proceso muere (incluso
//!      por crash o taskkill), el SO mata el motor y todos sus hijos (tesseract…).
//!   2. Cierre de stdin: el motor detecta EOF y sale.
//!   3. Watchdog en Python: vigila el PID padre (`--parent-pid`) y el heartbeat.
//!   4. Si el motor muere, este supervisor lo relanza con backoff (máx. 5 en 2 min).

use std::{
    collections::{HashMap, VecDeque},
    io,
    path::{Path, PathBuf},
    process::Stdio,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};

use serde::Serialize;
use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_notification::NotificationExt;
use tokio::{
    io::{AsyncBufReadExt, AsyncWriteExt, BufReader},
    process::Command,
    sync::{mpsc, oneshot, Notify},
};

pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(15);
const PING_INTERVAL: Duration = Duration::from_secs(5);
const PING_TIMEOUT: Duration = Duration::from_secs(3);
const MAX_MISSED_PINGS: u32 = 3;
const MAX_RESTARTS_PER_WINDOW: usize = 5;
const RESTART_WINDOW: Duration = Duration::from_secs(120);
const MAX_LINE_BYTES: usize = 4 * 1024 * 1024;
/// Código de salida del motor para errores no recuperables (config/migración).
/// Con este código NO se reintenta: se muestra el error al usuario.
const EXIT_FATAL_CONFIG: i32 = 78;

#[cfg(windows)]
const ENGINE_EXE: &str = "superifttt-engine.exe";
#[cfg(not(windows))]
const ENGINE_EXE: &str = "superifttt-engine";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum EngineStatus {
    Starting,
    Running,
    Restarting { attempt: usize },
    Failed { reason: String },
    Stopped,
}

#[derive(Debug, thiserror::Error)]
pub enum SidecarError {
    #[error("el motor no está en ejecución")]
    NotRunning,
    #[error("tiempo de espera agotado")]
    Timeout,
    #[error("el motor terminó durante la llamada")]
    Crashed,
    #[error("error del motor {code}: {message}")]
    Rpc {
        code: i64,
        message: String,
        data: Option<Value>,
    },
    #[error("E/S: {0}")]
    Io(#[from] io::Error),
    #[error("JSON: {0}")]
    Json(#[from] serde_json::Error),
}

type Reply = Result<Value, SidecarError>;

pub struct SidecarManager {
    writer: Mutex<Option<mpsc::Sender<String>>>,
    pending: Mutex<HashMap<u64, oneshot::Sender<Reply>>>,
    next_id: AtomicU64,
    status: Mutex<EngineStatus>,
    shutting_down: AtomicBool,
    supervisor_alive: AtomicBool,
    kill: Notify,
}

impl SidecarManager {
    pub fn new() -> Self {
        Self {
            writer: Mutex::new(None),
            pending: Mutex::new(HashMap::new()),
            next_id: AtomicU64::new(1),
            status: Mutex::new(EngineStatus::Stopped),
            shutting_down: AtomicBool::new(false),
            supervisor_alive: AtomicBool::new(false),
            kill: Notify::new(),
        }
    }

    pub fn status(&self) -> EngineStatus {
        self.status.lock().unwrap().clone()
    }

    fn set_status(&self, app: &AppHandle, status: EngineStatus) {
        *self.status.lock().unwrap() = status.clone();
        let _ = app.emit("engine://status", status);
    }

    /// Petición JSON-RPC al motor. Única vía de comunicación Rust → Python.
    pub async fn call(&self, method: &str, params: Value, timeout: Duration) -> Reply {
        let writer = self
            .writer
            .lock()
            .unwrap()
            .clone()
            .ok_or(SidecarError::NotRunning)?;
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = oneshot::channel();
        self.pending.lock().unwrap().insert(id, tx);

        let line = serde_json::to_string(&json!({
            "jsonrpc": "2.0", "id": id, "method": method, "params": params
        }))?;
        if writer.send(line).await.is_err() {
            self.pending.lock().unwrap().remove(&id);
            return Err(SidecarError::NotRunning);
        }
        match tokio::time::timeout(timeout, rx).await {
            Ok(Ok(reply)) => reply,
            Ok(Err(_)) => Err(SidecarError::Crashed),
            Err(_) => {
                self.pending.lock().unwrap().remove(&id);
                Err(SidecarError::Timeout)
            }
        }
    }

    /// Cierre ordenado (menú "Salir"): pedir al motor que termine, esperar
    /// hasta 3 s y, si sigue vivo, matarlo.
    pub async fn shutdown(&self) {
        self.shutting_down.store(true, Ordering::SeqCst);
        let _ = self
            .call("system.shutdown", json!({ "reason": "user_quit" }), Duration::from_secs(2))
            .await;
        let deadline = Instant::now() + Duration::from_secs(3);
        while self.writer.lock().unwrap().is_some() && Instant::now() < deadline {
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        self.kill.notify_one();
    }

    /// Síncrono, para RunEvent::Exit. No espera.
    pub fn kill_now(&self) {
        self.shutting_down.store(true, Ordering::SeqCst);
        self.kill.notify_one();
    }

    fn fail_all_pending(&self) {
        for (_, tx) in self.pending.lock().unwrap().drain() {
            let _ = tx.send(Err(SidecarError::Crashed));
        }
    }
}

/// Arranca supervisor + heartbeat. Llamar una sola vez desde setup().
pub fn start(app: AppHandle) {
    spawn_supervisor(app.clone());
    let mgr = app.state::<Arc<SidecarManager>>().inner().clone();
    tauri::async_runtime::spawn(heartbeat(mgr));
}

/// Relanza el supervisor tras un estado Failed (botón "Reiniciar motor").
pub fn spawn_supervisor(app: AppHandle) {
    let mgr = app.state::<Arc<SidecarManager>>().inner().clone();
    if mgr.supervisor_alive.swap(true, Ordering::SeqCst) {
        return; // ya hay uno corriendo
    }
    mgr.shutting_down.store(false, Ordering::SeqCst);
    tauri::async_runtime::spawn(async move {
        supervise(&app, &mgr).await;
        mgr.supervisor_alive.store(false, Ordering::SeqCst);
    });
}

async fn supervise(app: &AppHandle, mgr: &Arc<SidecarManager>) {
    let mut crashes: VecDeque<Instant> = VecDeque::new();
    loop {
        mgr.set_status(app, EngineStatus::Starting);
        let outcome = run_once(app, mgr).await;

        if mgr.shutting_down.load(Ordering::SeqCst) {
            mgr.set_status(app, EngineStatus::Stopped);
            return;
        }
        match &outcome {
            Ok(code) if code.code() == Some(EXIT_FATAL_CONFIG) => {
                let reason = "Error de configuración o de base de datos. Revise el log del motor.".to_string();
                mgr.set_status(app, EngineStatus::Failed { reason });
                return;
            }
            Ok(code) => log::error!("el motor terminó inesperadamente: {code}"),
            Err(e) => log::error!("no se pudo lanzar el motor: {e}"),
        }

        let now = Instant::now();
        crashes.push_back(now);
        while crashes
            .front()
            .is_some_and(|t| now.duration_since(*t) > RESTART_WINDOW)
        {
            crashes.pop_front();
        }
        if crashes.len() > MAX_RESTARTS_PER_WINDOW {
            let reason = format!(
                "El motor se ha detenido {} veces en {} s.",
                crashes.len(),
                RESTART_WINDOW.as_secs()
            );
            let _ = app
                .notification()
                .builder()
                .title("Super IFTTT: motor detenido")
                .body(&reason)
                .show();
            mgr.set_status(app, EngineStatus::Failed { reason });
            return;
        }
        let attempt = crashes.len();
        mgr.set_status(app, EngineStatus::Restarting { attempt });
        // 1 s, 2 s, 4 s, 8 s, 16 s
        tokio::time::sleep(Duration::from_millis(500 * 2u64.pow(attempt as u32))).await;
    }
}

struct EngineLaunch {
    program: PathBuf,
    args: Vec<String>,
    cwd: Option<PathBuf>,
    data_dir: PathBuf,
    resources_dir: PathBuf,
}

fn resolve_engine(app: &AppHandle) -> Result<EngineLaunch, SidecarError> {
    // %APPDATA%\SuperIFTTT  (Roaming): DB, config.yaml, logs, plugins (v2)
    // Windows resuelve %APPDATA% con SHGetKnownFolderPath, NO con la variable de entorno:
    // SUPERIFTTT_DATA_DIR permite aislar el perfil (E2E, pruebas de soporte) sin tocar los datos reales.
    let data_dir = match std::env::var_os("SUPERIFTTT_DATA_DIR").filter(|v| !v.is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => app
            .path()
            .data_dir()
            .map_err(|e| io::Error::other(e.to_string()))?
            .join("SuperIFTTT"),
    };
    std::fs::create_dir_all(&data_dir)?;
    let exe_dir = std::env::current_exe()?
        .parent()
        .map(Path::to_path_buf)
        .ok_or_else(|| io::Error::other("no se pudo resolver el directorio del ejecutable"))?;

    // Desarrollo: SUPERIFTTT_DEV_PYTHON=ruta\a\.venv\Scripts\python.exe
    #[cfg(debug_assertions)]
    if let Ok(python) = std::env::var("SUPERIFTTT_DEV_PYTHON") {
        let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../src-python");
        return Ok(EngineLaunch {
            program: python.into(),
            args: vec!["-m".into(), "superifttt".into()],
            cwd: Some(src),
            data_dir,
            resources_dir: exe_dir,
        });
    }

    // Producción (layout de Inno Setup):
    //   {app}\SuperIFTTT.exe
    //   {app}\engine\superifttt-engine.exe   (Nuitka --standalone)
    //   {app}\tesseract\tesseract.exe
    Ok(EngineLaunch {
        program: exe_dir.join("engine").join(ENGINE_EXE),
        args: vec![],
        cwd: None,
        data_dir,
        resources_dir: exe_dir,
    })
}

async fn run_once(
    app: &AppHandle,
    mgr: &Arc<SidecarManager>,
) -> Result<std::process::ExitStatus, SidecarError> {
    let launch = resolve_engine(app)?;
    let mut cmd = Command::new(&launch.program);
    cmd.args(&launch.args)
        .arg("--parent-pid")
        .arg(std::process::id().to_string())
        .arg("--data-dir")
        .arg(&launch.data_dir)
        .arg("--resources-dir")
        .arg(&launch.resources_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUTF8", "1")
        .kill_on_drop(true);
    if let Some(dir) = &launch.cwd {
        cmd.current_dir(dir);
    }
    #[cfg(windows)]
    {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = cmd.spawn()?;

    #[cfg(windows)]
    if let Some(handle) = child.raw_handle() {
        if let Err(e) = job::global().and_then(|j| j.assign(handle)) {
            // No es fatal: quedan el EOF de stdin y el watchdog del motor.
            log::error!("no se pudo asignar el motor al Job Object: {e}");
        }
    }

    let stdin = child.stdin.take().expect("stdin configurado como pipe");
    let stdout = child.stdout.take().expect("stdout configurado como pipe");
    let stderr = child.stderr.take().expect("stderr configurado como pipe");

    let (tx, mut rx) = mpsc::channel::<String>(256);
    *mgr.writer.lock().unwrap() = Some(tx);

    // Escritor: una única tarea posee stdin → los mensajes nunca se entrelazan.
    let writer_task = tauri::async_runtime::spawn(async move {
        let mut stdin = stdin;
        while let Some(line) = rx.recv().await {
            if stdin.write_all(line.as_bytes()).await.is_err()
                || stdin.write_all(b"\n").await.is_err()
                || stdin.flush().await.is_err()
            {
                break;
            }
        }
        // Al soltar stdin el motor ve EOF y termina.
    });

    let (app_r, mgr_r) = (app.clone(), mgr.clone());
    let reader_task = tauri::async_runtime::spawn(async move {
        // TODO(v1): lector con límite de bytes ANTES de bufferizar la línea.
        let mut lines = BufReader::new(stdout).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            if line.len() > MAX_LINE_BYTES {
                log::warn!("mensaje del motor descartado: {} bytes", line.len());
                continue;
            }
            handle_line(&app_r, &mgr_r, &line);
        }
    });

    let stderr_task = tauri::async_runtime::spawn(async move {
        let mut lines = BufReader::new(stderr).lines();
        while let Ok(Some(line)) = lines.next_line().await {
            log::warn!(target: "engine", "{line}");
        }
    });

    let status = tokio::select! {
        s = child.wait() => s?,
        _ = mgr.kill.notified() => {
            let _ = child.start_kill();
            child.wait().await?
        }
    };

    *mgr.writer.lock().unwrap() = None;
    mgr.fail_all_pending();
    writer_task.abort();
    let _ = reader_task.await;
    stderr_task.abort();
    Ok(status)
}

async fn heartbeat(mgr: Arc<SidecarManager>) {
    let mut missed = 0u32;
    let mut tick = tokio::time::interval(PING_INTERVAL);
    loop {
        tick.tick().await;
        if mgr.status() != EngineStatus::Running {
            missed = 0;
            continue;
        }
        match mgr.call("system.ping", json!({}), PING_TIMEOUT).await {
            Ok(_) => missed = 0,
            Err(e) => {
                missed += 1;
                log::warn!("ping al motor fallido ({missed}/{MAX_MISSED_PINGS}): {e}");
                if missed >= MAX_MISSED_PINGS {
                    log::error!("motor colgado: se fuerza reinicio");
                    mgr.kill.notify_one(); // el supervisor lo relanza
                    missed = 0;
                }
            }
        }
    }
}

fn handle_line(app: &AppHandle, mgr: &SidecarManager, line: &str) {
    let msg: Value = match serde_json::from_str(line) {
        Ok(v) => v,
        Err(e) => {
            log::warn!("línea no JSON en stdout del motor (¿print perdido?): {e}");
            return;
        }
    };
    let id = msg.get("id").and_then(Value::as_u64);
    let method = msg.get("method").and_then(Value::as_str);
    match (id, method) {
        // Respuesta a una petición nuestra
        (Some(id), None) => {
            let Some(tx) = mgr.pending.lock().unwrap().remove(&id) else {
                return; // llegó tarde (timeout ya vencido)
            };
            let reply = match msg.get("error") {
                Some(err) => Err(SidecarError::Rpc {
                    code: err.get("code").and_then(Value::as_i64).unwrap_or(-32603),
                    message: err
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or("error desconocido")
                        .to_string(),
                    data: err.get("data").cloned(),
                }),
                None => Ok(msg.get("result").cloned().unwrap_or(Value::Null)),
            };
            let _ = tx.send(reply);
        }
        // Notificación del motor
        (None, Some(method)) => {
            let params = msg.get("params").cloned().unwrap_or(Value::Null);
            handle_notification(app, mgr, method, params);
        }
        _ => log::warn!("mensaje JSON-RPC inesperado del motor"),
    }
}

/// Lista blanca de notificaciones motor → Rust. Cualquier otra se ignora.
fn handle_notification(app: &AppHandle, mgr: &SidecarManager, method: &str, params: Value) {
    match method {
        "engine.ready" => {
            mgr.set_status(app, EngineStatus::Running);
            let _ = app.emit("engine://ready", &params);
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                if let Err(e) = crate::commands::sync_rule_hotkeys(&app).await {
                    log::warn!("no se pudieron sincronizar los atajos de reglas: {e:?}");
                }
                if let Err(e) = crate::commands::sync_autostart(&app).await {
                    log::warn!("no se pudo sincronizar el autoarranque: {e:?}");
                }
            });
        }
        // { "events": [ {ts, level, source, rule_id, execution_id, message}, ... ] }
        // El motor agrupa logs cada 250 ms para no saturar la webview.
        "log.batch" => {
            let _ = app.emit("engine://log", params);
        }
        "execution.update" => {
            let _ = app.emit("engine://execution", params);
        }
        "license.changed" => {
            let _ = app.emit("engine://license", params);
        }
        "hotkeys.changed" => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                let _ = crate::commands::sync_rule_hotkeys(&app).await;
            });
        }
        "ui.notify" => {
            let title: String = params
                .get("title")
                .and_then(Value::as_str)
                .unwrap_or("Super IFTTT")
                .chars()
                .take(64)
                .collect();
            let body: String = params
                .get("body")
                .and_then(Value::as_str)
                .unwrap_or("")
                .chars()
                .take(256)
                .collect();
            let _ = app.notification().builder().title(title).body(body).show();
        }
        other => log::warn!("notificación desconocida del motor: {other}"),
    }
}

#[cfg(windows)]
mod job {
    //! Job Object con JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. El handle no se
    //! cierra nunca de forma explícita: lo cierra el SO al morir este proceso,
    //! y en ese momento mata el motor y sus descendientes.
    use std::{io, os::windows::io::RawHandle, sync::OnceLock};
    use windows_sys::Win32::{
        Foundation::HANDLE,
        System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
    };

    pub struct JobObject(HANDLE);
    // El HANDLE de un Job Object se puede usar desde cualquier hilo.
    unsafe impl Send for JobObject {}
    unsafe impl Sync for JobObject {}

    static JOB: OnceLock<Result<JobObject, String>> = OnceLock::new();

    pub fn global() -> io::Result<&'static JobObject> {
        JOB.get_or_init(|| JobObject::kill_on_close().map_err(|e| e.to_string()))
            .as_ref()
            .map_err(|e| io::Error::other(e.clone()))
    }

    impl JobObject {
        fn kill_on_close() -> io::Result<Self> {
            unsafe {
                let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if job.is_null() {
                    return Err(io::Error::last_os_error());
                }
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const _,
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if ok == 0 {
                    return Err(io::Error::last_os_error());
                }
                Ok(Self(job))
            }
        }

        pub fn assign(&self, process: RawHandle) -> io::Result<()> {
            let ok = unsafe { AssignProcessToJobObject(self.0, process as HANDLE) };
            if ok == 0 {
                Err(io::Error::last_os_error())
            } else {
                Ok(())
            }
        }
    }
}
