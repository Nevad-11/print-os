//! PRINT OS desktop shell.
//!
//! Starts the Python engine (PyInstaller folder `engine/printos-backend[.exe]`
//! in the app resources) on a free
//! loopback port with a random per-session token, waits until it accepts
//! connections and exposes {port, token, ready} to the UI. The engine is
//! stopped when the app exits. In development, set PRINTOS_DEV_BACKEND=1 to
//! use an engine started by hand (port 8765, token from PRINTOS_TOKEN).

use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{Manager, RunEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

#[derive(Clone, Serialize)]
struct BackendInfo {
    port: u16,
    token: String,
    ready: bool,
}

struct Backend {
    port: u16,
    token: String,
    ready: Arc<AtomicBool>,
    child: Mutex<Option<CommandChild>>,
    error: Arc<Mutex<Option<String>>>,
}

#[tauri::command]
fn backend_info(state: tauri::State<'_, Backend>) -> Result<BackendInfo, String> {
    if let Some(e) = state.error.lock().unwrap().clone() {
        return Err(e);
    }
    Ok(BackendInfo { port: state.port, token: state.token.clone(), ready: state.ready.load(Ordering::SeqCst) })
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0").and_then(|l| l.local_addr()).map(|a| a.port()).unwrap_or(8765)
}

fn random_token() -> String {
    let mut buf = [0u8; 32];
    getrandom::getrandom(&mut buf).expect("OS random generator unavailable");
    buf.iter().map(|b| format!("{b:02x}")).collect()
}

fn wait_ready(port: u16, ready: Arc<AtomicBool>, error: Arc<Mutex<Option<String>>>) {
    std::thread::spawn(move || {
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(60) {
            if error.lock().unwrap().is_some() {
                return;
            }
            if TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_millis(300)).is_ok() {
                ready.store(true, Ordering::SeqCst);
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        *error.lock().unwrap() = Some("Le moteur PRINT OS n'a pas démarré dans le délai imparti.".into());
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        // must be the first plugin: a second launch shows the window already open instead of starting again
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_notification::init())
        .invoke_handler(tauri::generate_handler![backend_info])
        .setup(|app| {
            let dev = std::env::var("PRINTOS_DEV_BACKEND").map(|v| v == "1").unwrap_or(false);
            let ready = Arc::new(AtomicBool::new(false));
            let error: Arc<Mutex<Option<String>>> = Arc::new(Mutex::new(None));
            let (port, token, child) = if dev {
                let token = std::env::var("PRINTOS_TOKEN").unwrap_or_else(|_| "dev".into());
                (8765, token, None)
            } else {
                let port = free_port();
                let token = random_token();
                let data_dir = app.path().app_data_dir()?;
                std::fs::create_dir_all(&data_dir)?;
                let exe = if cfg!(windows) { "printos-backend.exe" } else { "printos-backend" };
                let resources = app.path().resource_dir()?;
                let engine = resources.join("engine").join(exe);
                let (mut rx, child) = app
                    .shell()
                    .command(engine)
                    .args(["--port", &port.to_string(), "--data-dir", &data_dir.to_string_lossy()])
                    // token via environment, not argv (not visible in process listings)
                    .env("PRINTOS_TOKEN", &token)
                    // the engine exits by itself if this process disappears (crash, kill)
                    .env("PRINTOS_PARENT_PID", std::process::id().to_string())
                    // the built interface, served by the engine to phones when phone access is on
                    .env("PRINTOS_UI_DIST", resources.join("ui"))
                    .spawn()?;
                let err = error.clone();
                tauri::async_runtime::spawn(async move {
                    while let Some(ev) = rx.recv().await {
                        if let CommandEvent::Terminated(p) = ev {
                            *err.lock().unwrap() = Some(match p.code {
                                Some(3) => "PRINT OS est déjà ouvert sur ces données : fermez l'autre fenêtre, puis réessayez.".into(),
                                code => format!("Le moteur PRINT OS s'est arrêté (code {:?}).", code),
                            });
                        }
                    }
                });
                (port, token, Some(child))
            };
            wait_ready(port, ready.clone(), error.clone());
            app.manage(Backend { port, token, ready, child: Mutex::new(child), error });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building PRINT OS");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = handle.try_state::<Backend>() {
                if let Some(child) = state.child.lock().unwrap().take() {
                    let _ = child.kill();
                }
            }
        }
    });
}
