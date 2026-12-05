//! Phone shell (Android, iOS; #685): the pinning forwarder, in-app QR scanning, alert
//! notifications and, on Android, the opt-in foreground service that keeps watching with the
//! screen off. The UI is still the bundled console.
//!
//! - The forwarder (`link`) starts before the window, and the window gets `{port, key, platform}`
//!   through an initialization script, so the console's first request already goes through it.
//! - The QR scanner on Android is the app's own `veyltrace-scanner` plugin (`ScannerPlugin.kt`:
//!   zxing-cpp on CameraX frames, decoded on the phone, with no network code). On
//!   iOS it is `tauri-plugin-barcode-scanner` (Apple's AVFoundation). The mobile-only capabilities
//!   `capabilities/android.json` and `capabilities/ios.json` allow only the scan, cancel and camera
//!   permission commands, and on Android the token vault's three. The desktop app grants no
//!   capability. Lead decision for #685: ML Kit reported telemetry through Google Play services, so
//!   it is gone from the APK.
//! - The console's device token on Android is in the app's own `veyltrace-vault` plugin
//!   (`VaultPlugin.kt`, #685 Phase 3): sealed with an AES-256-GCM key that the Android Keystore
//!   generated and never lets out. On iOS it is still in the webview's storage.
//! - The watch setting (target, pin, token, background) is kept in the app's private storage, so
//!   watching resumes after the app restarts; Android keeps app storage out of backups
//!   (`allowBackup="false"`). A disabled setting is saved without its token.
//! - When the gateway refuses the token (401), the watcher's `on_refused` hook stops the foreground
//!   service and saves the setting as off, so neither the "Watching" notification nor the next
//!   launch keeps a dead watch going; the status reports `refused` until watching is turned on
//!   again (review of #685).
//! - Alert notifications on Android are posted by `WatchPlugin.kt` (`notify`), which gives them a
//!   lock-screen public version without the text, "Veyltrace alert" only: the text names services
//!   and root causes (review of #685). `tauri-plugin-notification` 2.8.1 cannot set one. iOS uses
//!   that plugin, and Android falls back to it if the plugin call fails.

use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use tauri::plugin::{Builder as PluginBuilder, PluginHandle, TauriPlugin};
use tauri::{AppHandle, Manager, Runtime, WebviewUrl, WebviewWindowBuilder, Wry};
use tauri_plugin_notification::{NotificationExt, PermissionState};

use crate::link::watch::{Notifier, WatchRequest, WatchStatus, Watcher};
use crate::link::{self, Control};

const WATCH_FILE: &str = "watch.json";
#[cfg(target_os = "android")]
const PLATFORM: &str = "android";
#[cfg(not(target_os = "android"))]
const PLATFORM: &str = "ios";

/// The runtime the forwarder and the watcher run on, kept for the app's lifetime.
struct Runtime0(#[allow(dead_code)] tokio::runtime::Runtime); // reason: only held, never read

/// The Android foreground-service plugin (`WatchPlugin.kt`); none on iOS.
struct Background<R: Runtime>(Option<PluginHandle<R>>);

pub fn configure(builder: tauri::Builder<Wry>) -> tauri::Builder<Wry> {
    #[cfg(target_os = "ios")]
    let builder = builder.plugin(tauri_plugin_barcode_scanner::init());
    builder
        .plugin(tauri_plugin_notification::init())
        .plugin(scanner_plugin())
        .plugin(vault_plugin())
        .plugin(background_plugin())
        .setup(|app| {
            setup(app.handle()).map_err(|e| -> Box<dyn std::error::Error> { e.into() })?;
            Ok(())
        })
}

/// The Android QR scanner (`ScannerPlugin.kt`). It has no Rust commands: the console's calls go
/// straight to the Kotlin plugin, as far as `capabilities/android.json` allows.
fn scanner_plugin<R: Runtime>() -> TauriPlugin<R> {
    PluginBuilder::new("veyltrace-scanner")
        .setup(|_app, api| {
            #[cfg(target_os = "android")]
            api.register_android_plugin("dev.veyltrace.console", "ScannerPlugin")?;
            #[cfg(not(target_os = "android"))]
            let _ = api;
            Ok(())
        })
        .build()
}

/// The Android token vault (`VaultPlugin.kt`, #685 Phase 3): the device token sealed with an
/// AES-256-GCM key that the Android Keystore holds, instead of in webview storage. No Rust
/// commands either: `capabilities/android.json` lets the console call its `load`, `save` and
/// `clear`. iOS has none yet (the token stays in webview storage there).
fn vault_plugin<R: Runtime>() -> TauriPlugin<R> {
    PluginBuilder::new("veyltrace-vault")
        .setup(|_app, api| {
            #[cfg(target_os = "android")]
            api.register_android_plugin("dev.veyltrace.console", "VaultPlugin")?;
            #[cfg(not(target_os = "android"))]
            let _ = api;
            Ok(())
        })
        .build()
}

fn background_plugin<R: Runtime>() -> TauriPlugin<R> {
    PluginBuilder::new("veyltrace-background")
        .setup(|app, api| {
            #[cfg(target_os = "android")]
            let handle = Some(api.register_android_plugin("dev.veyltrace.console", "WatchPlugin")?);
            #[cfg(not(target_os = "android"))]
            let handle = {
                let _ = api;
                None
            };
            app.manage(Background::<R>(handle));
            Ok(())
        })
        .build()
}

fn setup(app: &AppHandle) -> Result<(), String> {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .thread_name("veyltrace-link")
        .enable_all()
        .build()
        .map_err(|e| format!("cannot start the network runtime: {e}"))?;
    let notifier: Arc<dyn Notifier> = Arc::new(AppNotifier(app.clone()));
    let control = Arc::new(MobileControl {
        app: app.clone(),
        watcher: Watcher::new(runtime.handle().clone(), notifier),
        current: Mutex::new(None),
        apply: Mutex::new(()),
    });
    let weak = Arc::downgrade(&control);
    control.watcher.on_refused(move |generation| {
        if let Some(control) = weak.upgrade() {
            control.refused(generation);
        }
    });
    let link =
        link::start(runtime.handle(), control.clone()).map_err(|e| format!("cannot start the link: {e}"))?;
    app.manage(Runtime0(runtime));
    WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
        .initialization_script(link.script(PLATFORM, device_name().as_deref()))
        .build()
        .map_err(|e| format!("cannot open the window: {e}"))?;
    control.resume();
    Ok(())
}

/// The phone's model as the default device name (`link::device_model_name`). Android reads the
/// two system properties `Build.MANUFACTURER` and `Build.MODEL` come from; iOS gives none here, and
/// the console names it from the user agent ("iPhone", "iPad").
fn device_name() -> Option<String> {
    #[cfg(target_os = "android")]
    {
        link::device_model_name(
            &system_property(c"ro.product.manufacturer"),
            &system_property(c"ro.product.model"),
        )
    }
    #[cfg(not(target_os = "android"))]
    {
        None
    }
}

/// One Android system property, or "" (bionic's `__system_property_get`; values are at most 91
/// bytes, `PROP_VALUE_MAX` 92 with the terminator).
#[cfg(target_os = "android")]
fn system_property(name: &std::ffi::CStr) -> String {
    let mut value = [0 as libc::c_char; 92];
    // SAFETY: `name` is NUL-terminated and `value` holds PROP_VALUE_MAX bytes, as bionic requires;
    // it writes at most that many bytes and always ends them with a NUL, and `value` starts zeroed,
    // so `CStr::from_ptr` finds a terminator inside the buffer either way.
    let text = unsafe {
        libc::__system_property_get(name.as_ptr(), value.as_mut_ptr());
        std::ffi::CStr::from_ptr(value.as_ptr())
    };
    text.to_string_lossy().into_owned()
}

struct AppNotifier(AppHandle);

impl Notifier for AppNotifier {
    fn notify(&self, id: i32, title: &str, body: &str) {
        #[cfg(target_os = "android")]
        if let Some(handle) = self.0.try_state::<Background<Wry>>().and_then(|b| b.0.clone()) {
            let args = serde_json::json!({ "id": id, "title": title, "body": body });
            if handle.run_mobile_plugin::<serde_json::Value>("notify", args).is_ok() {
                return;
            }
        }
        let _ = self.0.notification().builder().id(id).title(title).body(body).show();
    }
}

struct MobileControl {
    app: AppHandle,
    watcher: Watcher,
    /// The request in force (with its token), or None when off.
    current: Mutex<Option<WatchRequest>>,
    /// Held for the whole of `set_watch` and `refused`, so a refusal that arrives while a new
    /// watch is being set up cannot run between its steps and be overwritten (#685 review).
    apply: Mutex<()>,
}

impl MobileControl {
    fn file(&self) -> Option<PathBuf> {
        self.app.path().app_data_dir().ok().map(|dir| dir.join(WATCH_FILE))
    }

    fn save(&self, request: Option<&WatchRequest>) {
        let Some(path) = self.file() else { return };
        match request {
            Some(request) => {
                if let Some(dir) = path.parent() {
                    let _ = std::fs::create_dir_all(dir);
                }
                let mut request = request.clone();
                if !request.enabled {
                    request.token.clear(); // a setting that is off keeps no token
                }
                if let Ok(json) = serde_json::to_vec(&request) {
                    let _ = std::fs::write(&path, json);
                }
            }
            None => {
                let _ = std::fs::remove_file(&path);
            }
        }
    }

    /// The gateway refused the token: stop the foreground service and save the setting as off
    /// (without its token), so the next launch does not resume a watch that cannot work. The
    /// watcher keeps its `refused` state for the status. `generation` is the refused watch's: if
    /// `set_watch` started a newer one before this got the `apply` lock, that watch owns the
    /// service and the setting, and this does nothing (#685 review).
    fn refused(&self, generation: u64) {
        let _apply = self.apply.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        if self.watcher.generation() != generation {
            return;
        }
        self.background(false, "");
        let previous = self.current.lock().ok().and_then(|mut current| current.take());
        let disabled =
            previous.map(|request| WatchRequest { enabled: false, token: String::new(), ..request });
        match disabled {
            Some(request) => self.save(Some(&request)),
            None => self.save(None),
        }
    }

    /// Start watching again after an app restart, if it was on.
    fn resume(&self) {
        let saved = self
            .file()
            .and_then(|path| std::fs::read(path).ok())
            .and_then(|bytes| serde_json::from_slice::<WatchRequest>(&bytes).ok());
        if let Some(request) = saved.filter(|r| r.enabled) {
            let _ = self.set_watch(request);
        }
    }

    fn permission(&self, ask: bool) -> String {
        let notification = self.app.notification();
        let state = if ask {
            match notification.permission_state() {
                Ok(PermissionState::Granted) => Ok(PermissionState::Granted),
                _ => notification.request_permission(),
            }
        } else {
            notification.permission_state()
        };
        match state {
            Ok(PermissionState::Granted) => "granted",
            Ok(PermissionState::Denied) => "denied",
            Ok(_) => "prompt",
            Err(_) => "unknown",
        }
        .to_owned()
    }

    fn background(&self, on: bool, host: &str) {
        let Some(handle) = self.app.try_state::<Background<Wry>>().and_then(|b| b.0.clone()) else {
            return;
        };
        let command = if on { "start" } else { "stop" };
        let _ = handle.run_mobile_plugin::<serde_json::Value>(command, serde_json::json!({ "host": host }));
    }

    fn status(&self, notifications: String) -> WatchStatus {
        let current = self.current.lock().ok().and_then(|c| c.clone());
        WatchStatus {
            enabled: current.as_ref().is_some_and(|c| c.enabled),
            background: current.as_ref().is_some_and(|c| c.background),
            state: self.watcher.state(),
            notifications,
            background_supported: cfg!(target_os = "android"),
            last_alert: self.watcher.last_alert(),
        }
    }
}

impl Control for MobileControl {
    fn watch_status(&self) -> WatchStatus {
        self.status(self.permission(false))
    }

    fn set_watch(&self, request: WatchRequest) -> Result<WatchStatus, String> {
        let _apply = self.apply.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        if !request.enabled {
            self.watcher.stop();
            self.background(false, "");
            if let Ok(mut current) = self.current.lock() {
                *current = None;
            }
            self.save(None);
            return Ok(self.watch_status());
        }
        let notifications = self.permission(true);
        let host =
            link::tls::parse_target(&request.target).map(|t| t.authority()).map_err(|e| e.to_string())?;
        // Record the setting before the watch starts: a refusal (401) is handled under the same
        // lock afterwards and finds it, instead of racing ahead of it.
        self.save(Some(&request));
        if let Ok(mut current) = self.current.lock() {
            *current = Some(request.clone());
        }
        self.background(request.background && cfg!(target_os = "android"), &host);
        if let Err(err) = self.watcher.start(&request) {
            self.background(false, "");
            if let Ok(mut current) = self.current.lock() {
                *current = None;
            }
            self.save(None);
            return Err(err.to_string());
        }
        Ok(self.status(notifications))
    }
}
