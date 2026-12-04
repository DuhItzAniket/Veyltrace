//! What the shell pages (shell/*.html) and the console receive and send, and where each window may
//! navigate.
//!
//! Pages get their data as `window.__VT__` from an initialization script and press buttons by
//! navigating to `http://shell-action.invalid/<name>`; the window's navigation handler runs the
//! action and cancels the navigation. `.invalid` never resolves (RFC 2606), so a missed handler
//! cannot reach the network. The console in the main window gets `window.__VEYLTRACE_SHELL__` the
//! same way and may ask for a short, fixed list of actions (`ConsoleAction`; console/src/shell.ts).
//! Neither needs an IPC permission (AGENTS rule 2).

use serde::Serialize;
use tauri::Url;

pub const ACTION_HOST: &str = "shell-action.invalid";

/// Buttons on the shell pages.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Action {
    Retry,
    OpenLogs,
    Quit,
    LanOn,
    /// Listen on the local network, then open the console's pairing panel (#685).
    LanOnPair,
    Close,
    /// Updates window: check now, install the update found, the check-at-start switch (#685).
    CheckUpdates,
    InstallUpdate,
    AutoCheckOn,
    AutoCheckOff,
}

/// The action a navigation asks for, if it is one.
pub fn action_of(url: &Url) -> Option<Action> {
    if url.host_str() != Some(ACTION_HOST) {
        return None;
    }
    match url.path().trim_start_matches('/') {
        "retry" => Some(Action::Retry),
        "open-logs" => Some(Action::OpenLogs),
        "quit" => Some(Action::Quit),
        "lan-on" => Some(Action::LanOn),
        "lan-on-pair" => Some(Action::LanOnPair),
        "close" => Some(Action::Close),
        "check" => Some(Action::CheckUpdates),
        "install" => Some(Action::InstallUpdate),
        "auto-check-on" => Some(Action::AutoCheckOn),
        "auto-check-off" => Some(Action::AutoCheckOff),
        _ => None,
    }
}

/// What the console in the main window may ask the shell for (`ShellAction` in
/// console/src/shell.ts). Nothing else: an unknown name is cancelled and ignored.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConsoleAction {
    /// Open the Updates window.
    Updates,
    /// Listen on the local network and open the Devices page's pairing panel.
    LanOnPair,
    OpenData,
    OpenConfig,
    OpenLogs,
    RestartEngine,
}

/// The console's colour theme, when it names one (`?theme=light|dark`), so a window the console
/// opens can match it instead of the system's (audit W-14).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PageTheme {
    Light,
    Dark,
}

/// A console request: the action and, optionally, the console's theme.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ConsoleRequest {
    pub action: ConsoleAction,
    pub theme: Option<PageTheme>,
}

/// Where a navigation of the main window goes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MainNavigation {
    /// The console on the engine's origin: load it.
    Allow,
    /// A console request: run it, load nothing.
    Shell(ConsoleRequest),
    /// The reserved host with anything else: load nothing, run nothing.
    Ignore,
    /// Any other address: load nothing; links (http, https, mailto) open in the system browser.
    External,
}

/// The main window's navigation policy: the engine's console stays, console requests on the
/// reserved host run, everything else leaves the window.
pub fn main_navigation(url: &Url, port: u16) -> MainNavigation {
    if url.host_str() == Some(ACTION_HOST) {
        return console_request_of(url).map_or(MainNavigation::Ignore, MainNavigation::Shell);
    }
    if is_engine_page(url, port) {
        MainNavigation::Allow
    } else {
        MainNavigation::External
    }
}

/// A console request, only in its exact form: `http://shell-action.invalid/<name>`, no port, no
/// user, no fragment, and no query but an optional `theme`.
pub fn console_request_of(url: &Url) -> Option<ConsoleRequest> {
    if url.scheme() != "http"
        || url.host_str() != Some(ACTION_HOST)
        || url.port().is_some()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.fragment().is_some()
    {
        return None;
    }
    let action = match url.path() {
        "/updates" => ConsoleAction::Updates,
        "/lan-on-pair" => ConsoleAction::LanOnPair,
        "/open-data" => ConsoleAction::OpenData,
        "/open-config" => ConsoleAction::OpenConfig,
        "/open-logs" => ConsoleAction::OpenLogs,
        "/restart-engine" => ConsoleAction::RestartEngine,
        _ => return None,
    };
    let mut theme = None;
    for (key, value) in url.query_pairs() {
        match (key.as_ref(), value.as_ref()) {
            ("theme", "light") if theme.is_none() => theme = Some(PageTheme::Light),
            ("theme", "dark") if theme.is_none() => theme = Some(PageTheme::Dark),
            _ => return None,
        }
    }
    Some(ConsoleRequest { action, theme })
}

/// What the shell tells the console in the main window (`ShellInfo` in console/src/shell.ts).
/// Data only: the console renders it as text.
#[derive(Clone, Debug, Default, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ShellBridge {
    pub version: String,
    /// "on" when this build can update itself, else "off".
    pub updates: &'static str,
    pub auto_check: bool,
    pub data_dir: String,
    pub config_dir: String,
    pub logs_dir: String,
    pub lan: bool,
}

/// The event the console may listen for: the shell replaced `window.__VEYLTRACE_SHELL__` while the
/// page was open (the check-at-start switch changed, or the page finished loading).
pub const BRIDGE_EVENT: &str = "veyltrace-shell";

/// The main window's initialization script: `window.__VEYLTRACE_SHELL__ = Object.freeze(<json>);`.
pub fn bridge_script(bridge: &ShellBridge) -> String {
    let json = serde_json::to_string(bridge).unwrap_or_else(|_| "null".to_owned());
    format!("window.__VEYLTRACE_SHELL__ = Object.freeze({json});")
}

/// The same, for a page that is already open, then the event that says so.
pub fn bridge_refresh_script(bridge: &ShellBridge) -> String {
    format!("{} window.dispatchEvent(new Event({BRIDGE_EVENT:?}));", bridge_script(bridge))
}

/// The app's own assets (the shell pages): `tauri://localhost` on macOS and Linux,
/// `http(s)://tauri.localhost` on Windows.
pub fn is_shell_asset(url: &Url) -> bool {
    url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost")
}

/// The console the engine serves: `http://127.0.0.1:<port>/...` (or `localhost`) only.
pub fn is_engine_page(url: &Url, port: u16) -> bool {
    url.scheme() == "http"
        && matches!(url.host_str(), Some("127.0.0.1" | "localhost"))
        && url.port() == Some(port)
}

/// Links that leave the app open in the system browser or mail client; nothing else does.
pub fn opens_externally(url: &Url) -> bool {
    matches!(url.scheme(), "http" | "https" | "mailto")
}

/// `window.__VT__ = <payload>;`. serde_json output is a valid JavaScript literal, and the pages
/// render every field with textContent, never as HTML.
pub fn data_script<T: Serialize>(payload: &T) -> String {
    let json = serde_json::to_string(payload).unwrap_or_else(|_| "{}".to_owned());
    format!("window.__VT__ = {json};")
}

/// A splash status update, run with `eval` once the splash page is up.
pub fn status_script(step: &str, detail: &str) -> String {
    let json = serde_json::json!({ "step": step, "detail": detail });
    format!("window.vtStatus && window.vtStatus({json});")
}

#[derive(Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ErrorPage {
    pub title: String,
    pub message: String,
    pub log_path: String,
    pub log_tail: String,
    pub app_version: String,
    pub commit: String,
}

/// The page "Pair a phone…" shows while the engine listens only on this computer (#685): it asks
/// before turning on the network listener, which restarts the engine. Pairing itself happens in
/// the console's Devices page, which shows the one-time code and its QR code; no token or code
/// passes through the shell.
#[derive(Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PairPage {
    /// The HTTPS port phones will use, when one was chosen before (else the engine picks one).
    pub lan_port: Option<u16>,
    /// The Windows Firewall note applies.
    pub windows: bool,
}

/// The console route that opens the pairing panel with a fresh code.
pub const PAIR_ROUTE: &str = "/devices?pair=1";

/// Console routes the menus open (#685, Phase 3).
pub const HELP_ROUTE: &str = "/help";
pub const SHORTCUTS_ROUTE: &str = "/help/shortcuts";
pub const SETTINGS_ROUTE: &str = "/settings";
pub const IMPORT_ROUTE: &str = "/import";

/// An Updates window state update, run with `eval` while the window is open.
pub fn update_script<T: Serialize>(view: &T) -> String {
    let json = serde_json::to_string(view).unwrap_or_else(|_| "{}".to_owned());
    format!("window.__VT_UPDATE__ && window.__VT_UPDATE__({json});")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn actions_are_recognised_only_on_the_reserved_host() {
        assert_eq!(action_of(&url("http://shell-action.invalid/retry")), Some(Action::Retry));
        assert_eq!(action_of(&url("http://shell-action.invalid/open-logs")), Some(Action::OpenLogs));
        assert_eq!(action_of(&url("http://shell-action.invalid/lan-on")), Some(Action::LanOn));
        assert_eq!(action_of(&url("http://shell-action.invalid/lan-on-pair")), Some(Action::LanOnPair));
        assert_eq!(action_of(&url("http://shell-action.invalid/check")), Some(Action::CheckUpdates));
        assert_eq!(action_of(&url("http://shell-action.invalid/install")), Some(Action::InstallUpdate));
        assert_eq!(action_of(&url("http://shell-action.invalid/auto-check-on")), Some(Action::AutoCheckOn));
        assert_eq!(action_of(&url("http://shell-action.invalid/auto-check-off")), Some(Action::AutoCheckOff));
        assert_eq!(action_of(&url("http://shell-action.invalid/new-token")), None); // v1.0, gone
        assert_eq!(action_of(&url("http://shell-action.invalid/rm-rf")), None);
        assert_eq!(action_of(&url("http://127.0.0.1:5000/retry")), None);
        assert_eq!(action_of(&url("http://evil.example/shell-action.invalid/quit")), None);
    }

    #[test]
    fn console_requests_are_the_six_names_in_their_exact_form() {
        let req = |action| Some(ConsoleRequest { action, theme: None });
        let at = |s: &str| console_request_of(&url(s));
        assert_eq!(at("http://shell-action.invalid/updates"), req(ConsoleAction::Updates));
        assert_eq!(at("http://shell-action.invalid/lan-on-pair"), req(ConsoleAction::LanOnPair));
        assert_eq!(at("http://shell-action.invalid/open-data"), req(ConsoleAction::OpenData));
        assert_eq!(at("http://shell-action.invalid/open-config"), req(ConsoleAction::OpenConfig));
        assert_eq!(at("http://shell-action.invalid/open-logs"), req(ConsoleAction::OpenLogs));
        assert_eq!(at("http://shell-action.invalid/restart-engine"), req(ConsoleAction::RestartEngine));
        assert_eq!(
            at("http://shell-action.invalid/updates?theme=dark"),
            Some(ConsoleRequest { action: ConsoleAction::Updates, theme: Some(PageTheme::Dark) })
        );
        assert_eq!(
            at("http://shell-action.invalid/updates?theme=light").and_then(|r| r.theme),
            Some(PageTheme::Light)
        );
        // The shell pages' own buttons are not the console's to press.
        for name in ["quit", "retry", "install", "check", "auto-check-on", "lan-on", "close", "rm-rf", ""] {
            assert_eq!(at(&format!("http://shell-action.invalid/{name}")), None, "{name}");
        }
        // Only the exact form.
        for bad in [
            "https://shell-action.invalid/updates",
            "http://shell-action.invalid:8080/updates",
            "http://user@shell-action.invalid/updates",
            "http://shell-action.invalid/updates/",
            "http://shell-action.invalid/updates/x",
            "http://shell-action.invalid/UPDATES",
            "http://shell-action.invalid/updates#x",
            "http://shell-action.invalid/updates?theme=blue",
            "http://shell-action.invalid/updates?x=1",
            "http://shell-action.invalid/updates?theme=dark&theme=light",
            "http://shell-action.invalid.evil.example/updates",
            "http://evil.example/shell-action.invalid/updates",
        ] {
            assert_eq!(at(bad), None, "{bad}");
        }
    }

    #[test]
    fn main_window_policy_keeps_the_console_and_never_opens_the_reserved_host() {
        let port = 51234;
        let nav = |s: &str| main_navigation(&url(s), port);
        assert_eq!(nav("http://127.0.0.1:51234/runs/abc"), MainNavigation::Allow);
        assert_eq!(nav("http://localhost:51234/help/shortcuts"), MainNavigation::Allow);
        assert_eq!(
            nav("http://shell-action.invalid/restart-engine"),
            MainNavigation::Shell(ConsoleRequest { action: ConsoleAction::RestartEngine, theme: None })
        );
        // Unknown or malformed requests are swallowed, never handed to the system browser.
        assert_eq!(nav("http://shell-action.invalid/quit"), MainNavigation::Ignore);
        assert_eq!(nav("http://shell-action.invalid:1/updates"), MainNavigation::Ignore);
        assert_eq!(nav("https://shell-action.invalid/updates"), MainNavigation::Ignore);
        assert_eq!(nav("http://127.0.0.1:8000/"), MainNavigation::External);
        assert_eq!(nav("https://github.com/DuhItzAniket/Veyltrace"), MainNavigation::External);
        assert_eq!(nav("file:///C:/Windows/"), MainNavigation::External);
    }

    #[test]
    fn the_bridge_is_a_frozen_json_literal() {
        let bridge = ShellBridge {
            version: "1.1.0".into(),
            updates: "off",
            auto_check: false,
            data_dir: r"C:\Users\x\veyltrace-data".into(),
            config_dir: "</script>".into(),
            logs_dir: "/l".into(),
            lan: true,
        };
        let script = bridge_script(&bridge);
        assert!(script.starts_with("window.__VEYLTRACE_SHELL__ = Object.freeze({"), "{script}");
        for key in [
            r#""version":"1.1.0""#,
            r#""updates":"off""#,
            r#""autoCheck":false"#,
            r#""dataDir":"C:\\Users\\x\\veyltrace-data""#,
            r#""configDir":"</script>""#,
            r#""logsDir":"/l""#,
            r#""lan":true"#,
        ] {
            assert!(script.contains(key), "{key} in {script}");
        }
        let refresh = bridge_refresh_script(&bridge);
        assert!(refresh.starts_with(&script));
        assert!(refresh.ends_with(r#"window.dispatchEvent(new Event("veyltrace-shell"));"#), "{refresh}");
        assert_eq!(
            update_script(&serde_json::json!({"phase": "checking"})),
            r#"window.__VT_UPDATE__ && window.__VT_UPDATE__({"phase":"checking"});"#
        );
    }

    #[test]
    fn engine_pages_need_loopback_and_the_exact_port() {
        assert!(is_engine_page(&url("http://127.0.0.1:51234/runs/abc"), 51234));
        assert!(is_engine_page(&url("http://localhost:51234/"), 51234));
        assert!(!is_engine_page(&url("http://127.0.0.1:8000/"), 51234));
        assert!(!is_engine_page(&url("https://127.0.0.1:51234/"), 51234));
        assert!(!is_engine_page(&url("http://192.168.1.4:51234/"), 51234));
        assert!(!is_engine_page(&url("http://127.0.0.1.evil.example:51234/"), 51234));
    }

    #[test]
    fn shell_assets_and_external_links() {
        assert!(is_shell_asset(&url("tauri://localhost/error.html")));
        assert!(is_shell_asset(&url("http://tauri.localhost/error.html")));
        assert!(!is_shell_asset(&url("http://127.0.0.1:1/")));
        assert!(opens_externally(&url("https://example.org/paper")));
        assert!(opens_externally(&url("mailto:someone@example.org")));
        assert!(!opens_externally(&url("file:///C:/Windows/System32/calc.exe")));
        assert!(!opens_externally(&url("javascript:alert(1)")));
    }

    #[test]
    fn scripts_carry_json_literals() {
        let page = ErrorPage { message: "</script><b>".into(), ..ErrorPage::default() };
        let script = data_script(&page);
        assert!(script.starts_with("window.__VT__ = {"));
        assert!(script.contains(r#""message":"</script><b>""#));
        let pair = data_script(&PairPage { lan_port: Some(52345), windows: true });
        assert!(pair.contains(r#""lanPort":52345"#) && pair.contains(r#""windows":true"#));
        let status = status_script("Starting", "it's \"quoted\"");
        assert_eq!(
            status,
            r#"window.vtStatus && window.vtStatus({"detail":"it's \"quoted\"","step":"Starting"});"#
        );
    }
}
