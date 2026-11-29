//! Veyltrace app shell (Tauri 2, #679).
//!
//! One project, two shapes:
//! - Desktop (Windows, macOS, Linux) runs the engine locally. Rust starts the bundled CPython as
//!   `python -I -m veyltrace_gateway --port <free>`, waits for `/api/v1/health`, then points the
//!   main window at the console the gateway serves on that same origin.
//! - Mobile (Android, iOS) has no engine: pyarrow and duckdb publish no phone wheels. The window
//!   loads the bundled console build, which connects to a paired gateway (its Connect screen).
//!
//! Neither shape registers commands or grants IPC permissions to web content (no capabilities
//! file): the console only talks HTTP to the gateway, exactly as it does in a browser.

#[cfg(desktop)]
mod desktop;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default().plugin(tauri_plugin_opener::init());
    #[cfg(desktop)]
    let builder = desktop::configure(builder);
    let app = builder
        .build(tauri::generate_context!())
        .unwrap_or_else(|err| panic!("cannot start the Veyltrace shell: {err}"));
    app.run(|handle, event| {
        #[cfg(desktop)]
        desktop::on_run_event(handle, &event);
        #[cfg(mobile)]
        let _ = (handle, event);
    });
}
