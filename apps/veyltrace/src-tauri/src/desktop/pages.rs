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
    Close,
    /// Show the "a new token ends every earlier pairing" page before minting one.
    ConfirmToken,
    /// Mint a new token (the person confirmed on that page).
    NewToken,
    /// Mint a new token, then listen on the local network.
    NewTokenLan,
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
        "close" => Some(Action::Close),
        "confirm-token" => Some(Action::ConfirmToken),
        "new-token" => Some(Action::NewToken),
        "new-token-lan" => Some(Action::NewTokenLan),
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

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ErrorPage {
    pub title: String,
    pub message: String,
    pub log_path: String,
    pub log_tail: String,
    pub app_version: String,
    pub commit: String,
}

#[derive(Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PairPage {
    pub ok: bool,
    /// Why pairing failed (empty on success).
    pub message: String,
    /// The command's output when it failed, for the log-like box.
    pub output: String,
    pub url: String,
    pub token: String,
    /// The QR code as an SVG document.
    pub qr_svg: String,
    pub lan: bool,
    /// Ask before minting: a new token ends every earlier pairing (and, with the network on,
    /// restarts the engine). No pairing is shown while this is true.
    pub confirm: bool,
    /// On the confirm page: minting also turns on "Listen on the local network".
    pub enable_lan: bool,
}

impl PairPage {
    /// A pairing to show again, without minting a new token.
    pub fn showing(pairing: &Pairing, lan: bool) -> Self {
        Self {
            ok: true,
            qr_svg: qr_svg(&pairing.pair).unwrap_or_default(),
            url: pairing.url.clone(),
            token: pairing.token.clone(),
            lan,
            ..Self::default()
        }
    }

    /// The confirm page shown before a token is minted.
    pub fn confirming(lan: bool, enable_lan: bool) -> Self {
        Self { confirm: true, lan, enable_lan, ..Self::default() }
    }
}

/// What `python -m veyltrace_gateway pair --json` prints: one JSON line.
#[derive(Clone, Debug, PartialEq, Eq, serde::Deserialize)]
pub struct Pairing {
    /// The gateway origin a phone should use.
    pub url: String,
    pub token: String,
    /// The QR payload: compact JSON `{"token", "url", "veyltrace_pair"}`, never a URL with the
    /// token in its query (06 §3.6).
    pub pair: String,
}

/// The pairing line in the command's output (the last line that parses), if any.
pub fn parse_pairing(output: &str) -> Option<Pairing> {
    output.lines().rev().find_map(|line| serde_json::from_str::<Pairing>(line.trim()).ok())
}

/// The QR code for `payload` as SVG: dark modules on white with the standard quiet zone, which is
/// what phone cameras scan reliably in either app theme.
pub fn qr_svg(payload: &str) -> Option<String> {
    use qrcode::render::svg;
    let code = qrcode::QrCode::with_error_correction_level(payload.as_bytes(), qrcode::EcLevel::M).ok()?;
    Some(
        code.render::<svg::Color<'_>>()
            .min_dimensions(280, 280)
            .dark_color(svg::Color("#000000"))
            .light_color(svg::Color("#ffffff"))
            .build(),
    )
}

/// The console's runtime connection key (console/src/connection.ts, docs/06 §5.6).
const CONNECTION_KEY: &str = "veyltrace.connection";

/// Give the desktop console the gateway token after pairing turned auth on: store it under the
/// console's connection key, same origin, and reload once. A console set up for another gateway
/// (non-empty origin) is left alone.
pub fn console_token_script(token: &str) -> String {
    let key = serde_json::to_string(CONNECTION_KEY).unwrap_or_default();
    let token = serde_json::to_string(token).unwrap_or_default();
    format!(
        "(function(){{try{{var k={key},t={token};var c=JSON.parse(localStorage.getItem(k)||'{{}}')||{{}};\
         if(c.origin)return;if(c.token===t)return;\
         localStorage.setItem(k,JSON.stringify({{origin:'',token:t}}));location.reload();}}catch(e){{}}}})();"
    )
}

/// Drop ANSI escape sequences (colours, cursor moves) from captured terminal output, keeping
/// the text, including the block characters of a terminal QR code.
pub fn strip_ansi(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if c != '\u{1b}' {
            out.push(c);
            continue;
        }
        if chars.peek() == Some(&'[') {
            chars.next();
            // CSI: parameters and intermediates up to one final byte in '@'..='~'.
            for next in chars.by_ref() {
                if ('@'..='~').contains(&next) {
                    break;
                }
            }
        } else {
            chars.next();
        }
    }
    out.replace("\r\n", "\n")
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
        assert_eq!(action_of(&url("http://shell-action.invalid/confirm-token")), Some(Action::ConfirmToken));
        assert_eq!(action_of(&url("http://shell-action.invalid/new-token")), Some(Action::NewToken));
        assert_eq!(action_of(&url("http://shell-action.invalid/new-token-lan")), Some(Action::NewTokenLan));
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
        let page = PairPage { ok: true, message: "</script><b>".into(), ..PairPage::default() };
        let script = data_script(&page);
        assert!(script.starts_with("window.__VT__ = {"));
        assert!(script.contains(r#""message":"</script><b>""#));
        let status = status_script("Starting", "it's \"quoted\"");
        assert_eq!(
            status,
            r#"window.vtStatus && window.vtStatus({"detail":"it's \"quoted\"","step":"Starting"});"#
        );
    }

    #[test]
    fn pairing_line_is_found_and_drawn() {
        let output = "log line\n{\"pair\": \"{\\\"token\\\":\\\"t0k\\\",\\\"url\\\":\\\"http://192.168.1.4:51234\\\",\\\"veyltrace_pair\\\":1}\", \"token\": \"t0k\", \"token_file\": \"x\", \"url\": \"http://192.168.1.4:51234\"}\n";
        let pairing = parse_pairing(output).unwrap();
        assert_eq!(pairing.url, "http://192.168.1.4:51234");
        assert_eq!(pairing.token, "t0k");
        assert!(pairing.pair.contains("\"veyltrace_pair\":1"));
        let svg = qr_svg(&pairing.pair).unwrap();
        assert!(svg.starts_with("<?xml") && svg.contains("<svg") && svg.contains("#000000"));
        assert!(parse_pairing("usage: python -m veyltrace_gateway\nerror: unrecognized arguments").is_none());
    }

    #[test]
    fn a_shown_pairing_mints_nothing_and_the_confirm_page_shows_no_token() {
        let pairing = Pairing { url: "http://192.168.1.4:1".into(), token: "t0k".into(), pair: "{}".into() };
        let shown = PairPage::showing(&pairing, true);
        assert!(shown.ok && !shown.confirm && shown.lan && shown.token == "t0k" && !shown.qr_svg.is_empty());
        let confirm = PairPage::confirming(false, true);
        assert!(confirm.confirm && confirm.enable_lan && !confirm.ok && confirm.token.is_empty());
    }

    #[test]
    fn token_script_quotes_the_token_and_respects_another_origin() {
        let script = console_token_script("a'b\"c");
        assert!(script.contains(r#"t="a'b\"c""#));
        assert!(script.contains(r#"k="veyltrace.connection""#));
        assert!(script.contains("if(c.origin)return;"));
    }

    #[test]
    fn ansi_sequences_are_removed() {
        assert_eq!(strip_ansi("\u{1b}[1;32mok\u{1b}[0m\r\n\u{2588}\u{2580}"), "ok\n\u{2588}\u{2580}");
        assert_eq!(strip_ansi("plain"), "plain");
        assert_eq!(strip_ansi("cut\u{1b}"), "cut");
    }
}
