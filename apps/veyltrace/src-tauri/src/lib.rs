//! Veyltrace app shell (Tauri 2, #679).
//!
//! One project, two shapes:
//! - Desktop (Windows, macOS, Linux) runs the engine locally. Rust starts the bundled CPython as
//!   `python -I -m veyltrace_gateway --port <free>`, waits for `/api/v1/health`, then points the
//!   main window at the console the gateway serves on that same origin.
//! - Mobile (Android, iOS) has no engine: pyarrow and duckdb publish no phone wheels. The window
//!   loads the bundled console build, which connects to a paired gateway (its Connect screen).
//!
//! The desktop shape registers no commands and grants no IPC permission to web content: the
//! console only talks HTTP to the gateway, exactly as it does in a browser, and reaches the shell
//! through an initialization script and reserved navigations (`desktop/pages.rs`, #685). A
//! signed desktop build can update itself (`desktop/updates.rs`). The phone shape grants
//! one capability per platform: `capabilities/android.json` for the app's own zxing-cpp scanner
//! and token vault plugins, `capabilities/ios.json` for the barcode plugin. It sends every
//! gateway request through its pinning forwarder (`link`, `mobile.rs`; #685).

#[cfg(desktop)]
mod desktop;
mod link;
#[cfg(mobile)]
mod mobile;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default().plugin(tauri_plugin_opener::init());
    #[cfg(desktop)]
    let builder = desktop::configure(builder);
    #[cfg(mobile)]
    let builder = mobile::configure(builder);
    #[allow(unused_mut)] // only the desktop shape changes the context
    let mut context = tauri::generate_context!();
    #[cfg(desktop)]
    desktop::prepare_context(&mut context);
    let app = builder.build(context).unwrap_or_else(|err| panic!("cannot start the Veyltrace shell: {err}"));
    app.run(|handle, event| {
        #[cfg(desktop)]
        desktop::on_run_event(handle, &event);
        #[cfg(mobile)]
        let _ = (handle, event);
    });
}
