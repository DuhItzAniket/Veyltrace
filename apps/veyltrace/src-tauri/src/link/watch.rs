//! Phone alerts without a push service (#685; ADR 20261204-ak-connections-and-security).
//!
//! The watcher holds `GET /api/v1/live/events` open to the paired gateway, through the same pinned
//! connection as the forwarder, and posts a local notification for every `alert_fired` and for
//! every live run that ends (`run_progress` with event `done` or `failed`; for `done` it reads the
//! run's verdict to name the status and the root cause).
//!
//! - It runs in the app's process. Android freezes a cached app within minutes, so screen-off
//!   alerts need the opt-in foreground service (`background`), which keeps the process alive and
//!   shows a permanent silent notification. iOS has no such service: alerts arrive while the app is
//!   open.
//! - Reconnects back off from 2 s to 60 s. The gateway sends a keep-alive comment every
//!   `live.events_keepalive_s` (25 s); with nothing for `STALE` the connection counts as dead.
//!   A reconnect sends `Last-Event-ID`, so alerts published meanwhile still arrive.
//! - A 401 means this phone was revoked (or the token is wrong): the watcher stops and says so
//!   once, instead of retrying a token that will never work, and runs its `on_refused` hook once,
//!   with which the phone shell stops the foreground service and saves the setting as off (review
//!   of #685: the service and its "Watching" notification used to outlive the watcher).
//! - The token is held in memory and, so that watching survives an app restart, in the app's
//!   private storage (`save`/`load` in the shell), as the console's own webview storage holds it.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use bytes::Bytes;
use http_body_util::{BodyExt, Empty};
use hyper::Request;
use serde::{Deserialize, Serialize};
use tokio::task::JoinHandle;

use super::tls::{parse_pin, parse_target, LinkError, Target};

/// No byte for this long (three keep-alives and some) means the connection is dead.
const STALE: Duration = Duration::from_secs(80);
const BACKOFF_MIN: Duration = Duration::from_secs(2);
const BACKOFF_MAX: Duration = Duration::from_secs(60);

/// The console's request (`POST /__veyltrace/watch`).
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct WatchRequest {
    pub enabled: bool,
    #[serde(default)]
    pub background: bool,
    #[serde(default)]
    pub target: String,
    #[serde(default)]
    pub pin: Option<String>,
    #[serde(default)]
    pub token: String,
}

/// What the console shows (`GET /__veyltrace/watch`).
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct WatchStatus {
    pub enabled: bool,
    pub background: bool,
    /// off | connecting | connected | retrying | refused
    pub state: &'static str,
    /// granted | denied | prompt | unknown
    pub notifications: String,
    pub background_supported: bool,
    /// When the last alert arrived (gateway data time, ISO), or null.
    pub last_alert: Option<String>,
}

/// Posts a notification (the shell's notification plugin; a recorder in tests). `id` comes from
/// [`notification_id`] of the event's key, so a repeat of one event replaces its own notification
/// and never another unread alert.
pub trait Notifier: Send + Sync + 'static {
    fn notify(&self, id: i32, title: &str, body: &str);
}

/// Run once when the gateway refuses the token (401), after the state is `refused`, with the
/// generation of the watch that was refused: the shell acts only if no newer watch replaced it.
pub type RefusedHook = Arc<dyn Fn(u64) + Send + Sync + 'static>;

/// Alert notification ids start here; the Android foreground service's own id (7317) is below.
const NOTIFICATION_ID_BASE: u32 = 10_000;
/// Ids span `NOTIFICATION_ID_BASE .. NOTIFICATION_ID_BASE + NOTIFICATION_ID_SPAN`, within i32.
const NOTIFICATION_ID_SPAN: u32 = 1_000_000_000;

/// A stable notification id for an event key (`alert:<t_alert_ns>`, `run:<run_id>`, `refused`):
/// FNV-1a, so it is the same in every process. Ids from a per-process counter restarted at the
/// same number after the app was killed and replaced older unread alerts (#685 review).
pub fn notification_id(key: &str) -> i32 {
    let hash = key.bytes().fold(0x811c_9dc5_u32, |h, b| (h ^ u32::from(b)).wrapping_mul(0x0100_0193));
    i32::try_from(NOTIFICATION_ID_BASE + hash % NOTIFICATION_ID_SPAN).unwrap_or(i32::MAX)
}

#[derive(Default)]
struct State {
    state: &'static str,
    last_alert: Option<String>,
    last_event_id: Option<String>,
    /// Bumped by every start and stop, so a task that was replaced cannot report a refusal.
    generation: u64,
}

/// One watcher per app.
pub struct Watcher {
    runtime: tokio::runtime::Handle,
    notifier: Arc<dyn Notifier>,
    state: Arc<Mutex<State>>,
    task: Mutex<Option<JoinHandle<()>>>,
    on_refused: Mutex<Option<RefusedHook>>,
}

impl Watcher {
    pub fn new(runtime: tokio::runtime::Handle, notifier: Arc<dyn Notifier>) -> Self {
        Self {
            runtime,
            notifier,
            state: Arc::new(Mutex::new(State { state: "off", ..State::default() })),
            task: Mutex::new(None),
            on_refused: Mutex::new(None),
        }
    }

    /// Set the hook run once when the gateway refuses the token; it applies to watches started
    /// after this call.
    pub fn on_refused(&self, hook: impl Fn(u64) + Send + Sync + 'static) {
        if let Ok(mut slot) = self.on_refused.lock() {
            *slot = Some(Arc::new(hook));
        }
    }

    /// `off`, `connecting`, `connected`, `retrying` or `refused`.
    pub fn state(&self) -> &'static str {
        self.state.lock().map(|s| s.state).unwrap_or("off")
    }

    /// The generation of the current watch: bumped by every start and stop.
    pub fn generation(&self) -> u64 {
        self.state.lock().map(|s| s.generation).unwrap_or(0)
    }

    pub fn last_alert(&self) -> Option<String> {
        self.state.lock().ok().and_then(|s| s.last_alert.clone())
    }

    /// Stop any watch, then start one for this request; a bad target or pin is refused here.
    pub fn start(&self, request: &WatchRequest) -> Result<(), LinkError> {
        let target = parse_target(&request.target)?;
        let pin = match request.pin.as_deref().filter(|p| !p.is_empty()) {
            Some(text) => Some(parse_pin(text).ok_or_else(|| LinkError::BadTarget("bad pin".to_owned()))?),
            None => None,
        };
        self.stop();
        let token = request.token.clone();
        let state = self.state.clone();
        let notifier = self.notifier.clone();
        let hook = self.on_refused.lock().ok().and_then(|h| h.clone());
        let generation = match state.lock() {
            Ok(mut s) => {
                s.state = "connecting";
                s.last_event_id = None;
                s.generation += 1;
                s.generation
            }
            Err(_) => 0,
        };
        let task = self.runtime.spawn(run(target, pin, token, state, notifier, hook, generation));
        if let Ok(mut slot) = self.task.lock() {
            *slot = Some(task);
        }
        Ok(())
    }

    pub fn stop(&self) {
        if let Some(task) = self.task.lock().ok().and_then(|mut slot| slot.take()) {
            task.abort();
        }
        if let Ok(mut s) = self.state.lock() {
            s.state = "off";
            s.generation += 1;
        }
    }
}

fn set(state: &Mutex<State>, value: &'static str) {
    if let Ok(mut s) = state.lock() {
        s.state = value;
    }
}

async fn run(
    target: Target,
    pin: Option<[u8; 32]>,
    token: String,
    state: Arc<Mutex<State>>,
    notifier: Arc<dyn Notifier>,
    on_refused: Option<RefusedHook>,
    generation: u64,
) {
    let mut backoff = BACKOFF_MIN;
    loop {
        let last = state.lock().ok().and_then(|s| s.last_event_id.clone());
        match stream_once(&target, pin, &token, last, &state, notifier.as_ref()).await {
            Outcome::Refused => {
                // A watch started or stopped meanwhile owns the state; this one only ends.
                let current = match state.lock() {
                    Ok(mut s) if s.generation == generation => {
                        s.state = "refused";
                        true
                    }
                    _ => false,
                };
                if current {
                    notifier.notify(
                        notification_id("refused"),
                        "Veyltrace alerts stopped",
                        "The server no longer accepts this phone. Pair it again to get alerts.",
                    );
                    if let Some(hook) = on_refused {
                        hook(generation);
                    }
                }
                return;
            }
            Outcome::WasConnected => backoff = BACKOFF_MIN,
            Outcome::Failed => {}
        }
        set(&state, "retrying");
        tokio::time::sleep(backoff).await;
        backoff = (backoff * 2).min(BACKOFF_MAX);
    }
}

enum Outcome {
    Refused,
    WasConnected,
    Failed,
}

fn get(target: &Target, path: &str, token: &str, last: Option<&str>) -> Request<Empty<Bytes>> {
    let mut builder = Request::get(path)
        .header("host", target.authority())
        .header("authorization", format!("Bearer {token}"))
        .header("x-veyltrace-client", "phone-watcher");
    if path.ends_with("/events") {
        builder = builder.header("accept", "text/event-stream");
    }
    if let Some(id) = last {
        builder = builder.header("last-event-id", id);
    }
    builder.body(Empty::new()).expect("a valid request")
}

async fn stream_once(
    target: &Target,
    pin: Option<[u8; 32]>,
    token: &str,
    last: Option<String>,
    state: &Mutex<State>,
    notifier: &dyn Notifier,
) -> Outcome {
    let request = get(target, "/api/v1/live/events", token, last.as_deref());
    let Ok(response) = super::send(target, pin, request).await else { return Outcome::Failed };
    if response.status() == 401 {
        return Outcome::Refused;
    }
    if !response.status().is_success() {
        return Outcome::Failed;
    }
    set(state, "connected");
    let mut body = response.into_body();
    let mut parser = SseParser::default();
    loop {
        match tokio::time::timeout(STALE, body.frame()).await {
            Ok(Some(Ok(frame))) => {
                if let Some(data) = frame.data_ref() {
                    for event in parser.push(data) {
                        if let Some(id) = &event.id {
                            if let Ok(mut s) = state.lock() {
                                s.last_event_id = Some(id.clone());
                            }
                        }
                        handle_event(target, pin, token, &event, state, notifier).await;
                    }
                }
            }
            _ => return Outcome::WasConnected, // ended, broke, or stale
        }
    }
}

async fn handle_event(
    target: &Target,
    pin: Option<[u8; 32]>,
    token: &str,
    event: &SseEvent,
    state: &Mutex<State>,
    notifier: &dyn Notifier,
) {
    let data: serde_json::Value = serde_json::from_str(&event.data).unwrap_or(serde_json::Value::Null);
    match event.event.as_str() {
        "alert_fired" => {
            let services = data
                .get("entry_services")
                .and_then(|v| v.as_array())
                .map(|items| items.iter().filter_map(|s| s.as_str()).collect::<Vec<_>>().join(", "))
                .filter(|s| !s.is_empty())
                .unwrap_or_else(|| "an entry service".to_owned());
            let signal = data.get("signal").and_then(|v| v.as_str()).unwrap_or("its SLO");
            let t_alert = data.get("t_alert_ns").and_then(|v| v.as_i64());
            if let Ok(mut s) = state.lock() {
                s.last_alert = t_alert.map(iso_from_ns);
            }
            let key = match (t_alert, &event.id) {
                (Some(t), _) => format!("alert:{t}"),
                (None, Some(id)) => format!("alert-event:{id}"),
                (None, None) => "alert".to_owned(),
            };
            notifier.notify(
                notification_id(&key),
                "Veyltrace alert",
                &format!("{services} breached {signal}. Diagnosing now; you'll get the verdict here."),
            );
        }
        "run_progress" => {
            let run_id = data.get("run_id").and_then(|v| v.as_str()).unwrap_or("");
            let id = notification_id(&format!("run:{run_id}"));
            match data.get("event").and_then(|v| v.as_str()) {
                Some("done") => {
                    let text = verdict_text(target, pin, token, run_id).await;
                    notifier.notify(id, "Veyltrace diagnosis ready", &text);
                }
                Some("failed") => notifier.notify(
                    id,
                    "Veyltrace diagnosis failed",
                    "Open Veyltrace to see why the run failed.",
                ),
                _ => {}
            }
        }
        _ => {}
    }
}

/// "CONFIRMED: checkout" from the run's verdict, or a plain sentence when it cannot be read.
async fn verdict_text(target: &Target, pin: Option<[u8; 32]>, token: &str, run_id: &str) -> String {
    let fallback = "Open Veyltrace to see the verdict.".to_owned();
    if run_id.len() != 16 || !run_id.bytes().all(|b| b.is_ascii_hexdigit()) {
        return fallback;
    }
    let request = get(target, &format!("/api/v1/runs/{run_id}/verdict"), token, None);
    let Ok(response) = super::send(target, pin, request).await else { return fallback };
    if !response.status().is_success() {
        return fallback;
    }
    let Ok(collected) = response.into_body().collect().await else { return fallback };
    let verdict: serde_json::Value = serde_json::from_slice(&collected.to_bytes()).unwrap_or_default();
    let status = verdict.get("status").and_then(|v| v.as_str());
    let root =
        verdict.get("root").and_then(|r| r.get("service").and_then(|s| s.as_str()).or_else(|| r.as_str()));
    match (status, root) {
        (Some(status), Some(root)) => format!("{status}: {root}. Open Veyltrace for the evidence."),
        (Some(status), None) => format!("{status}. Open Veyltrace for the details."),
        _ => fallback,
    }
}

fn iso_from_ns(ns: i64) -> String {
    let secs = ns.div_euclid(1_000_000_000);
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    // Civil date from days since 1970-01-01 (H. Hinnant's algorithm).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!("{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z", rem / 3600, rem % 3600 / 60, rem % 60)
}

/// One server-sent event.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SseEvent {
    pub event: String,
    pub data: String,
    pub id: Option<String>,
}

/// Most bytes held while waiting for the end of one event (a priori: an alert event is under 1 KiB;
/// the server is pinned, this only bounds a misbehaving one).
const SSE_MAX: usize = 1 << 20;

/// Incremental `text/event-stream` parser (the HTML standard's framing, comments skipped). It works
/// on bytes: line ends are normalised before a block is cut (a `\r\n` split across two reads is one
/// line end), and a block is decoded only once complete, so a character split across reads stays
/// whole (review of #685).
#[derive(Default)]
pub struct SseParser {
    buffer: Vec<u8>,
}

/// `\r\n` and a lone `\r` become `\n`; a `\r` at the very end is kept, since its `\n` may come next.
fn normalise(bytes: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'\r' if i + 1 == bytes.len() => out.push(b'\r'),
            b'\r' if bytes[i + 1] == b'\n' => {
                out.push(b'\n');
                i += 1;
            }
            b'\r' => out.push(b'\n'),
            other => out.push(other),
        }
        i += 1;
    }
    out
}

impl SseParser {
    pub fn push(&mut self, chunk: &[u8]) -> Vec<SseEvent> {
        self.buffer.extend_from_slice(chunk);
        self.buffer = normalise(&self.buffer);
        if self.buffer.len() > SSE_MAX {
            self.buffer.clear();
            return Vec::new();
        }
        let mut events = Vec::new();
        while let Some(end) = self.buffer.windows(2).position(|w| w == b"\n\n") {
            let bytes: Vec<u8> = self.buffer.drain(..end + 2).collect();
            let block = String::from_utf8_lossy(&bytes);
            let (mut event, mut id, mut data) = ("message".to_owned(), None, Vec::new());
            for line in block.lines() {
                if line.is_empty() || line.starts_with(':') {
                    continue;
                }
                let (field, value) =
                    line.split_once(':').map_or((line, ""), |(f, v)| (f, v.strip_prefix(' ').unwrap_or(v)));
                match field {
                    "event" => event = value.to_owned(),
                    "data" => data.push(value.to_owned()),
                    "id" => id = Some(value.to_owned()),
                    _ => {}
                }
            }
            if !data.is_empty() || event != "message" {
                events.push(SseEvent { event, data: data.join("\n"), id });
            }
        }
        events
    }
}
