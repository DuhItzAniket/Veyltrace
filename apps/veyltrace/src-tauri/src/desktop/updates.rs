//! Desktop updates (#685; ADR 20261205-ak-first-run-help-import-updates, decision 1).
//!
//! `tauri-plugin-updater`, driven from Rust: no IPC permission, the Updates window (shell/updates.html)
//! presses its buttons through `http://shell-action.invalid/<name>` like the other shell pages, and
//! the shell pushes each new state into it with `eval` of `window.__VT_UPDATE__(<json>)`.
//!
//! - **On only in a signed build.** build.rs sets `cfg(veyltrace_updates)` when the build had
//!   `VEYLTRACE_UPDATER=1`, which `pnpm bundle` sets only when the signing key is in its environment
//!   (build.rs never names the key); otherwise the plugin is not registered and the window says
//!   "Updates are off in this build".
//! - **No network call without consent (NFR-6).** "Check now" is a click; the check at start is
//!   off until the person turns it on in the Updates window (`ShellSettings::auto_check`). This is
//!   the one network call of the shell that is not to the engine (apps/veyltrace AGENTS.md).
//! - **Signed.** The public key and the endpoint are compiled in from `tauri.updater.conf.json`
//!   (the same file the signed release build merges into its bundle config); the plugin verifies
//!   the download's minisign signature against that key before anything is installed.
//! - **Install** after a confirm: download with progress, verify, stop the engine, install,
//!   restart. On Windows the plugin starts the installer and exits the app itself.

use serde::Serialize;

/// The overlay a signed release build merges into its bundle config (README, "Signing"), and the
/// source of the key and endpoint compiled into the app.
const UPDATER_CONF: &str = include_str!("../../tauri.updater.conf.json");

/// True when this build can update itself.
pub const ENABLED: bool = cfg!(veyltrace_updates);

/// `"on"` or `"off"`, as `window.__VEYLTRACE_SHELL__.updates` says it.
pub fn bridge_word() -> &'static str {
    if ENABLED {
        "on"
    } else {
        "off"
    }
}

/// The `plugins.updater` object of `tauri.updater.conf.json`: `pubkey`, `endpoints`, `windows`.
pub fn plugin_config() -> serde_json::Value {
    serde_json::from_str::<serde_json::Value>(UPDATER_CONF)
        .ok()
        .and_then(|conf| conf.get("plugins").and_then(|p| p.get("updater")).cloned())
        .unwrap_or(serde_json::Value::Null)
}

/// Where an update is in its life, as the Updates window shows it.
#[derive(Clone, Debug, Default, Serialize, PartialEq, Eq)]
#[serde(tag = "phase", rename_all = "camelCase")]
// A build without updates only ever shows `Idle` (and its window says why).
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub enum UpdateState {
    /// Nothing checked since the app started.
    #[default]
    Idle,
    Checking,
    UpToDate,
    /// `date` is "5 December 2026" or empty; `notes` is the release's text, shown as plain text.
    Available {
        version: String,
        date: String,
        notes: String,
    },
    Downloading {
        version: String,
        received: u64,
        total: Option<u64>,
    },
    /// Verified; the engine is stopping and the installer runs.
    Installing {
        version: String,
    },
    Failed {
        message: String,
    },
}

impl UpdateState {
    /// A check or an install is running: buttons that start another wait.
    #[cfg_attr(not(veyltrace_updates), allow(dead_code))]
    pub fn busy(&self) -> bool {
        matches!(
            self,
            UpdateState::Checking | UpdateState::Downloading { .. } | UpdateState::Installing { .. }
        )
    }
}

/// Everything the Updates window shows (`window.__VT__` and each `__VT_UPDATE__` call).
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct UpdateView {
    /// This build can update itself.
    pub enabled: bool,
    /// The running version and engine build.
    pub version: String,
    pub commit: String,
    pub auto_check: bool,
    /// "windows", "macos" or "linux": what the install step looks like there.
    pub platform: &'static str,
    pub state: UpdateState,
}

pub fn platform() -> &'static str {
    if cfg!(windows) {
        "windows"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else {
        "linux"
    }
}

/// "5 December 2026" from a year, month name and day; no clock and no locale.
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub fn date_words(year: i32, month: &str, day: u8) -> String {
    format!("{day} {month} {year}")
}

/// Whether a download progress step is worth a repaint: every whole percent, or every 4 MiB when
/// the size is unknown. A 70 MB installer arrives in many small chunks; repainting each one would
/// flood the window with `eval`s.
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub fn progress_step(before: u64, after: u64, total: Option<u64>) -> bool {
    const UNKNOWN_SIZE_STEP: u64 = 4 << 20;
    match total {
        Some(total) if total > 0 => before.saturating_mul(100) / total != after.saturating_mul(100) / total,
        _ => before / UNKNOWN_SIZE_STEP != after / UNKNOWN_SIZE_STEP,
    }
}

/// What failed, for the plain-words message.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub enum Stage {
    Check,
    Download,
    Install,
}

/// What kind of failure, independent of the plugin's error type (so the words are testable).
#[derive(Clone, Debug, PartialEq, Eq)]
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub enum Problem {
    /// No connection at all: offline, DNS, a refused connection.
    Offline,
    /// Connected, but no answer in time.
    TimedOut,
    /// GitHub answered with an error status.
    Status(u16),
    /// GitHub answered, but there is no update information (no release, or no latest.json).
    NoManifest,
    /// The update information is not what the app expects.
    BadManifest,
    /// No build for this kind of computer in the release.
    NoBuildForThisComputer(String),
    /// The download does not match the signature made with Veyltrace's key.
    BadSignature,
    /// The system's password prompt was dismissed (Linux packages).
    Cancelled,
    Other(String),
}

/// The message the Updates window shows. Plain words first; the technical detail only where it
/// helps someone ask for help.
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
pub fn problem_words(problem: &Problem, stage: Stage) -> String {
    let doing = match stage {
        Stage::Check => "check for updates",
        Stage::Download => "download the update",
        Stage::Install => "install the update",
    };
    match problem {
        Problem::Offline => format!(
            "Veyltrace could not reach GitHub, where its updates are published, to {doing}. Check that this computer is online and that a firewall or proxy lets it reach github.com, then try again."
        ),
        Problem::TimedOut => format!("GitHub did not answer in time, so Veyltrace could not {doing}. Try again later."),
        Problem::Status(code) => {
            format!("GitHub answered with an error (HTTP {code}), so Veyltrace could not {doing}. Try again later.")
        }
        Problem::NoManifest => {
            "GitHub has no update information for this app yet. Nothing was downloaded; try again later.".to_owned()
        }
        Problem::BadManifest => {
            "The update information on GitHub could not be read. Nothing was downloaded; try again later.".to_owned()
        }
        Problem::NoBuildForThisComputer(target) => format!(
            "The latest release has no update for this kind of computer ({target}). Nothing was downloaded."
        ),
        Problem::BadSignature => "The downloaded update is not signed with Veyltrace's key, so it was not installed. Your version is unchanged. Try again later; if this keeps happening, report it.".to_owned(),
        Problem::Cancelled => "The update was not installed: the system's password prompt was cancelled. Your version is unchanged.".to_owned(),
        Problem::Other(detail) => format!("Veyltrace could not {doing}: {detail}"),
    }
}

#[cfg(veyltrace_updates)]
pub use enabled::*;

#[cfg(veyltrace_updates)]
mod enabled {
    use std::sync::atomic::Ordering;
    use std::time::Duration;

    use tauri::{AppHandle, Manager};
    use tauri_plugin_updater::{Error, UpdaterExt};
    use tauri_plugin_window_state::AppHandleExt as _;

    use super::super::{boot, kept_window_state, log, open_updates, set_update_state, Shell};
    use super::{date_words, progress_step, Problem, Stage, UpdateState};

    /// How long a check may take (a priori: latest.json is a few hundred bytes behind one redirect).
    const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
    /// Why an install did not start: the engine was (re)starting at that moment.
    const ENGINE_STARTING: &str =
        "Veyltrace is restarting its engine. Wait until it is ready, then click Install again.";

    /// Ask GitHub for `latest.json` (the endpoint compiled in) and show what it says. `manual` is
    /// a click on Check now; the check at start (`false`) stays silent unless it finds an update,
    /// which opens the Updates window. Runs on the calling thread.
    pub fn check(app: &AppHandle, manual: bool) {
        {
            let shell = app.state::<Shell>();
            let mut inner = shell.lock();
            if inner.update.busy() {
                return;
            }
            inner.update = UpdateState::Checking;
        }
        super::super::push_update(app);
        log(
            app,
            if manual { "update check (asked)" } else { "update check (at start, allowed in settings)" },
        );
        let found = app.updater().map(|updater| {
            tauri::async_runtime::block_on(async {
                match tokio::time::timeout(CHECK_TIMEOUT, updater.check()).await {
                    Ok(result) => result.map_err(|err| failure_text(&err, Stage::Check)),
                    Err(_) => Err(super::problem_words(&Problem::TimedOut, Stage::Check)),
                }
            })
        });
        let found = found.unwrap_or_else(|err| Err(failure_text(&err, Stage::Check)));
        match found {
            Ok(Some(update)) => {
                log(app, &format!("update available: {}", update.version));
                let date = update
                    .date
                    .map(|d| date_words(d.year(), &d.month().to_string(), d.day()))
                    .unwrap_or_default();
                let state = UpdateState::Available {
                    version: update.version.clone(),
                    date,
                    notes: update.body.clone().unwrap_or_default(),
                };
                app.state::<Shell>().lock().pending = Some(update);
                set_update_state(app, state);
                if !manual {
                    open_updates(app, None);
                }
            }
            Ok(None) => {
                log(app, "no update");
                app.state::<Shell>().lock().pending = None;
                set_update_state(app, UpdateState::UpToDate);
            }
            Err(message) => {
                log(app, &format!("update check failed: {message}"));
                set_update_state(app, UpdateState::Failed { message });
            }
        }
    }

    /// Download the update the last check found (with progress), verify its signature, stop the
    /// engine, install it and restart. The page asked the person first. Runs on the calling thread.
    pub fn install(app: &AppHandle) {
        // Not while the engine (re)starts: the new engine would run from files the installer is
        // about to replace. A click once it is ready works.
        if app.state::<Shell>().booting.load(Ordering::SeqCst) {
            set_update_state(app, UpdateState::Failed { message: ENGINE_STARTING.to_owned() });
            return;
        }
        let update = {
            let shell = app.state::<Shell>();
            let mut inner = shell.lock();
            let Some(update) = inner.pending.clone() else { return };
            if inner.update.busy() {
                return;
            }
            inner.update =
                UpdateState::Downloading { version: update.version.clone(), received: 0, total: None };
            update
        };
        super::super::push_update(app);
        let version = update.version.clone();
        log(app, &format!("update download: {version}"));
        let mut received: u64 = 0;
        let downloaded = tauri::async_runtime::block_on(update.download(
            |chunk, total| {
                let before = received;
                received = received.saturating_add(chunk as u64);
                if progress_step(before, received, total) {
                    set_update_state(
                        app,
                        UpdateState::Downloading { version: version.clone(), received, total },
                    );
                }
            },
            || {},
        ));
        // `download` checked the signature against the compiled-in key before returning the bytes.
        let bytes = match downloaded {
            Ok(bytes) => bytes,
            Err(err) => {
                let message = failure_text(&err, Stage::Download);
                log(app, &format!("update download failed: {err}"));
                set_update_state(app, UpdateState::Failed { message });
                return;
            }
        };
        set_update_state(app, UpdateState::Installing { version: version.clone() });
        log(app, &format!("update install: {version}; stopping the engine"));
        let shell = app.state::<Shell>();
        if shell.booting.load(Ordering::SeqCst) {
            // A restart began during the download (Restart engine, the network switch).
            set_update_state(app, UpdateState::Failed { message: ENGINE_STARTING.to_owned() });
            return;
        }
        shell.installing.store(true, Ordering::SeqCst);
        stop_engine(app);
        let _ = app.save_window_state(kept_window_state());
        // Windows: the plugin starts the installer and exits the app (the engine is stopped; the
        // job object would end it anyway). macOS and Linux: it replaces the app, then we restart.
        match update.install(&bytes) {
            Ok(()) => {
                log(app, "update installed; restarting");
                app.restart();
            }
            Err(err) => {
                let message = failure_text(&err, Stage::Install);
                log(app, &format!("update install failed: {err}"));
                set_update_state(app, UpdateState::Failed { message });
                // The old version stays: bring its engine back.
                shell.installing.store(false, Ordering::SeqCst);
                boot(app);
            }
        }
    }

    /// Stop the engine on purpose: no watcher reports it as a crash.
    fn stop_engine(app: &AppHandle) {
        let shell = app.state::<Shell>();
        shell.generation.fetch_add(1, Ordering::SeqCst);
        let engine = shell.lock().engine.take();
        drop(engine);
    }

    /// The plugin's error as a `Problem`.
    pub fn problem_of(err: &Error) -> Problem {
        match err {
            Error::Reqwest(e) if e.is_timeout() => Problem::TimedOut,
            Error::Reqwest(e) if e.is_connect() || e.is_request() => Problem::Offline,
            Error::Reqwest(e) => match e.status() {
                Some(status) => Problem::Status(status.as_u16()),
                None if e.is_decode() || e.is_body() => Problem::BadManifest,
                None => Problem::Offline,
            },
            Error::Network(detail) => Problem::Other(detail.clone()),
            Error::ReleaseNotFound => Problem::NoManifest,
            Error::Serialization(_) | Error::Semver(_) | Error::UrlParse(_) | Error::FormatDate => {
                Problem::BadManifest
            }
            Error::TargetNotFound(target) => Problem::NoBuildForThisComputer(target.clone()),
            Error::TargetsNotFound(targets) => Problem::NoBuildForThisComputer(targets.join(", ")),
            Error::Minisign(_)
            | Error::Base64(_)
            | Error::SignatureUtf8(_)
            | Error::SignedVersionMismatch { .. }
            | Error::MissingSignedVersion => Problem::BadSignature,
            Error::AuthenticationFailed => Problem::Cancelled,
            other => Problem::Other(other.to_string()),
        }
    }

    pub fn failure_text(err: &Error, stage: Stage) -> String {
        super::problem_words(&problem_of(err), stage)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_compiled_in_config_names_the_release_endpoint_and_the_veyltrace_key() {
        let conf = plugin_config();
        assert_eq!(
            conf["endpoints"],
            serde_json::json!([
                "https://github.com/DuhItzAniket/Veyltrace/releases/latest/download/latest.json"
            ])
        );
        // Tauri's form of a minisign public key: the .pub file, base64. Its first line names the
        // key id; the private key never enters the repository.
        let pubkey = conf["pubkey"].as_str().unwrap_or_default();
        assert!(!pubkey.is_empty());
        let overlay: serde_json::Value = serde_json::from_str(UPDATER_CONF).unwrap();
        assert_eq!(overlay["bundle"]["createUpdaterArtifacts"], serde_json::json!(true));
        assert_eq!(conf["windows"]["installMode"], serde_json::json!("passive"));
        // The signature must name the version latest.json announces (the Tauri CLI 2.12 bundler
        // binds it), so an older signed release cannot be passed off as a newer one.
        assert_eq!(conf["requireSignedVersion"], serde_json::json!(true));
        // No `dangerous*` option, no downgrades.
        let keys: Vec<&str> = conf.as_object().unwrap().keys().map(String::as_str).collect();
        assert!(keys.iter().all(|k| !k.starts_with("dangerous") && *k != "allowDowngrades"), "{keys:?}");
    }

    #[test]
    fn the_bridge_word_follows_the_build() {
        assert_eq!(bridge_word(), if cfg!(veyltrace_updates) { "on" } else { "off" });
    }

    #[test]
    fn states_serialise_for_the_page() {
        let json = |s: &UpdateState| serde_json::to_value(s).unwrap();
        assert_eq!(json(&UpdateState::Idle), serde_json::json!({"phase": "idle"}));
        assert_eq!(json(&UpdateState::UpToDate), serde_json::json!({"phase": "upToDate"}));
        assert_eq!(
            json(&UpdateState::Available {
                version: "1.1.0".into(),
                date: "5 December 2026".into(),
                notes: "<b>".into()
            }),
            serde_json::json!({"phase": "available", "version": "1.1.0", "date": "5 December 2026", "notes": "<b>"})
        );
        assert_eq!(
            json(&UpdateState::Downloading { version: "1.1.0".into(), received: 5, total: None }),
            serde_json::json!({"phase": "downloading", "version": "1.1.0", "received": 5, "total": null})
        );
        let view = UpdateView {
            enabled: false,
            version: "1.1.0".into(),
            commit: "abc".into(),
            auto_check: true,
            platform: platform(),
            state: UpdateState::Failed { message: "m".into() },
        };
        let v = serde_json::to_value(&view).unwrap();
        assert_eq!(v["autoCheck"], serde_json::json!(true));
        assert_eq!(v["state"], serde_json::json!({"phase": "failed", "message": "m"}));
        assert!(UpdateState::Checking.busy() && !UpdateState::UpToDate.busy());
        assert!(UpdateState::Installing { version: String::new() }.busy());
    }

    #[test]
    fn progress_repaints_once_per_percent() {
        assert!(!progress_step(0, 9, Some(1000)));
        assert!(progress_step(9, 10, Some(1000)));
        assert!(!progress_step(10, 19, Some(1000)));
        assert!(progress_step(990, 1000, Some(1000)));
        // Unknown size: every 4 MiB.
        assert!(!progress_step(0, (4 << 20) - 1, None));
        assert!(progress_step((4 << 20) - 1, 4 << 20, None));
        assert!(!progress_step(0, 10, Some(0)));
        let mut paints = 0;
        let mut received = 0;
        for _ in 0..1000 {
            let next = received + 70_000;
            if progress_step(received, next, Some(70_000_000)) {
                paints += 1;
            }
            received = next;
        }
        assert_eq!(paints, 100);
    }

    #[test]
    fn dates_are_words() {
        assert_eq!(date_words(2026, "December", 5), "5 December 2026");
    }

    #[test]
    fn problems_are_plain_words() {
        let offline = problem_words(&Problem::Offline, Stage::Check);
        assert!(offline.starts_with("Veyltrace could not reach GitHub"), "{offline}");
        assert!(offline.contains("check for updates") && offline.contains("online"));
        assert!(problem_words(&Problem::Offline, Stage::Download).contains("download the update"));
        assert!(problem_words(&Problem::Status(503), Stage::Check).contains("HTTP 503"));
        let bad = problem_words(&Problem::BadSignature, Stage::Download);
        assert!(bad.contains("not signed with Veyltrace's key") && bad.contains("not installed"), "{bad}");
        assert!(problem_words(&Problem::NoBuildForThisComputer("linux-x86_64".into()), Stage::Check)
            .contains("(linux-x86_64)"));
        assert!(problem_words(&Problem::Cancelled, Stage::Install).contains("password prompt"));
        assert!(problem_words(&Problem::Other("disk full".into()), Stage::Install)
            .ends_with("could not install the update: disk full"));
        for problem in [Problem::NoManifest, Problem::BadManifest, Problem::TimedOut] {
            let words = problem_words(&problem, Stage::Check);
            assert!(!words.contains("gateway") && !words.is_empty());
        }
    }

    #[cfg(veyltrace_updates)]
    #[test]
    fn plugin_errors_map_to_problems() {
        use tauri_plugin_updater::Error;
        assert_eq!(problem_of(&Error::ReleaseNotFound), Problem::NoManifest);
        assert_eq!(problem_of(&Error::MissingSignedVersion), Problem::BadSignature);
        assert_eq!(
            problem_of(&Error::SignedVersionMismatch { signed: "1".into(), announced: "2".into() }),
            Problem::BadSignature
        );
        assert_eq!(problem_of(&Error::AuthenticationFailed), Problem::Cancelled);
        assert_eq!(
            problem_of(&Error::TargetNotFound("x".into())),
            Problem::NoBuildForThisComputer("x".into())
        );
        assert!(failure_text(&Error::ReleaseNotFound, Stage::Check).starts_with("GitHub has no update"));
    }
}
