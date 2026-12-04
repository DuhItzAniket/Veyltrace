//! What the shell pages (shell/*.html) receive and send, and where each window may navigate.
//!
//! Pages get their data as `window.__VT__` from an initialization script and press buttons by
//! navigating to `http://shell-action.invalid/<name>`; the window's navigation handler runs the
//! action and cancels the navigation. `.invalid` never resolves (RFC 2606), so a missed handler
//! cannot reach the network.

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
        _ => None,
    }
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
        assert_eq!(action_of(&url("http://shell-action.invalid/new-token")), None); // v1.0, gone
        assert_eq!(action_of(&url("http://shell-action.invalid/rm-rf")), None);
        assert_eq!(action_of(&url("http://127.0.0.1:5000/retry")), None);
        assert_eq!(action_of(&url("http://evil.example/shell-action.invalid/quit")), None);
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
