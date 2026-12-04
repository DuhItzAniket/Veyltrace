//! The phone app's pinning forwarder ("link", #685; ADR 20261204-ak-connections-and-security).
//!
//! Why: the gateway's certificate is self-signed and pinned by the SHA-256 the pairing QR code
//! carries, and a webview gives no reliable way to pin a certificate for `fetch()`. So the
//! console in the phone app never speaks TLS itself: it sends every gateway request to this
//! forwarder on `127.0.0.1:<random port>`, inside the app, and the forwarder opens the TLS
//! connection with the pin (`tls.rs`) and streams the answer back (event streams included).
//!
//! - The console learns `{port, key, platform}` from an initialization script the shell injects
//!   (`window.__VEYLTRACE_LINK__`); no IPC command is involved. On Android it also carries
//!   `device`, the phone's model (`device_model_name`), the default name it pairs under.
//! - Every request must carry `x-veyltrace-link: <key>`, a random 32-byte key made at launch, so
//!   another app on the phone cannot use the forwarder. It names its gateway in
//!   `x-veyltrace-target` and, when paired with a pin, `x-veyltrace-pin`. Those three headers, and
//!   the browser's `Origin`, `Referer` and `Sec-Fetch-*`, are removed before forwarding; the
//!   gateway's token guard still checks the device token the console sends.
//! - Plain `http://` is forwarded only to this phone's own loopback (`adb reverse`).
//! - CORS: the console's origin (the app's own) is cross-origin to `127.0.0.1`, so the forwarder
//!   answers preflights itself and adds `Access-Control-Allow-Origin` for the app origins only.
//! - Its own failures are 502 (403 for a wrong key) with the gateway's error shape and
//!   `x-veyltrace-link-error: 1`, codes in `LinkError::code`.
//! - `/__veyltrace/peer` returns the fingerprint a server presents (manual pairing; nothing is
//!   sent to it), and `/__veyltrace/watch` turns the alert watcher on and off (`watch.rs`).

#![cfg_attr(not(mobile), allow(dead_code))]

pub mod tls;
pub mod watch;

use std::convert::Infallible;
use std::net::SocketAddr;
use std::sync::Arc;

use bytes::Bytes;
use http_body_util::{combinators::BoxBody, BodyExt, Full, Limited};
use hyper::body::Incoming;
use hyper::header::{HeaderName, HeaderValue};
use hyper::service::service_fn;
use hyper::{HeaderMap, Method, Request, Response, StatusCode};
use hyper_util::rt::TokioIo;
use serde::Serialize;
use tokio::net::TcpListener;

pub use tls::{LinkError, Target};
use watch::{WatchRequest, WatchStatus};

/// The webview origins of the phone apps (Tauri 2), the only ones the forwarder answers CORS for.
pub const APP_ORIGINS: [&str; 3] = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"];
const KEY_HEADER: &str = "x-veyltrace-link";
const TARGET_HEADER: &str = "x-veyltrace-target";
const PIN_HEADER: &str = "x-veyltrace-pin";
const ERROR_HEADER: &str = "x-veyltrace-link-error";
/// Request headers never forwarded: the link's own, the browser's site metadata, hop-by-hop.
const DROPPED: [&str; 14] = [
    KEY_HEADER,
    TARGET_HEADER,
    PIN_HEADER,
    "origin",
    "referer",
    "sec-fetch-site",
    "sec-fetch-mode",
    "sec-fetch-dest",
    "connection",
    "keep-alive",
    "proxy-connection",
    "te",
    "upgrade",
    "host",
];
/// Largest control request body (a priori: a watch request is a few hundred bytes).
const CONTROL_BODY_MAX: usize = 16 * 1024;

pub type Body = BoxBody<Bytes, hyper::Error>;

/// What the forwarder's control routes ask of the app (the alert watcher).
pub trait Control: Send + Sync + 'static {
    fn watch_status(&self) -> WatchStatus;
    /// May block (a notification permission prompt): called on a blocking thread.
    fn set_watch(&self, request: WatchRequest) -> Result<WatchStatus, String>;
}

/// A running forwarder: where it listens and the key requests must carry.
pub struct Link {
    pub port: u16,
    key: String,
}

impl Link {
    /// The initialization script that tells the console where the link is.
    pub fn script(&self, platform: &str, device: Option<&str>) -> String {
        let mut value = serde_json::json!({ "port": self.port, "key": self.key, "platform": platform });
        if let Some(device) = device {
            value["device"] = serde_json::Value::from(device);
        }
        format!(
            "Object.defineProperty(window, '__VEYLTRACE_LINK__', {{ value: Object.freeze({value}), writable: false, configurable: false }});"
        )
    }
}

/// Longest model name passed on; the gateway cleans and caps names itself (`devices.clean_name`).
const DEVICE_NAME_MAX: usize = 64;

/// The phone's model as a readable device name, from Android's `Build.MANUFACTURER` and
/// `Build.MODEL` (the `ro.product.manufacturer` and `ro.product.model` properties): "motorola" and
/// "moto g35 5G" give "Moto g35 5G", "samsung" and "SM-S911B" give "Samsung SM-S911B". The maker is
/// dropped when the model already names it (its first word starts the maker's name or the model
/// starts with the maker). None when the model is empty, so the console falls back to "Android
/// phone". Never the name the person gave the phone in Settings, which often holds their own name
/// (lead decision, #685).
pub fn device_model_name(manufacturer: &str, model: &str) -> Option<String> {
    let clean = |text: &str| -> String {
        text.chars()
            .filter(|c| !c.is_control())
            .collect::<String>()
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
    };
    let (maker, model) = (clean(manufacturer), clean(model));
    if model.is_empty() {
        return None;
    }
    let (maker_lc, model_lc) = (maker.to_lowercase(), model.to_lowercase());
    let first = model_lc.split(' ').next().unwrap_or_default();
    let named = maker.is_empty()
        || model_lc.starts_with(&maker_lc)
        || (first.len() >= 3 && maker_lc.starts_with(first));
    let name = if named { model } else { format!("{} {model}", capitalise(&maker)) };
    Some(capitalise(&name).chars().take(DEVICE_NAME_MAX).collect())
}

/// Upper-case the first letter only ("moto g35" → "Moto g35"; "iPhone" stays).
fn capitalise(text: &str) -> String {
    let mut chars = text.chars();
    match chars.next() {
        Some(first) => first.to_uppercase().chain(chars).collect(),
        None => String::new(),
    }
}

/// A random key, hex: 32 bytes from the OS.
fn new_key() -> String {
    let mut bytes = [0u8; 32];
    ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut bytes)
        .expect("the OS gives random bytes");
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Compare without stopping at the first difference.
fn same(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// Bind `127.0.0.1:0` and serve on `runtime`; returns once the port is known.
pub fn start(runtime: &tokio::runtime::Handle, control: Arc<dyn Control>) -> std::io::Result<Link> {
    let key = new_key();
    let listener = runtime.block_on(TcpListener::bind(SocketAddr::from(([127, 0, 0, 1], 0))))?;
    let port = listener.local_addr()?.port();
    let shared = Arc::new(Shared { key: key.clone(), control });
    runtime.spawn(serve(listener, shared));
    Ok(Link { port, key })
}

struct Shared {
    key: String,
    control: Arc<dyn Control>,
}

async fn serve(listener: TcpListener, shared: Arc<Shared>) {
    loop {
        let Ok((stream, _)) = listener.accept().await else { continue };
        let shared = shared.clone();
        tokio::spawn(async move {
            let service = service_fn(move |req| handle(req, shared.clone()));
            let _ = hyper::server::conn::http1::Builder::new()
                .serve_connection(TokioIo::new(stream), service)
                .await;
        });
    }
}

fn full(bytes: impl Into<Bytes>) -> Body {
    Full::new(bytes.into()).map_err(|never: Infallible| match never {}).boxed()
}

#[derive(Serialize)]
struct ErrorDetail<'a> {
    code: &'a str,
    message: String,
}

#[derive(Serialize)]
struct ErrorBody<'a> {
    error: ErrorDetail<'a>,
}

fn error_response(err: &LinkError) -> Response<Body> {
    let body = ErrorBody { error: ErrorDetail { code: err.code(), message: err.to_string() } };
    let mut response = Response::new(full(serde_json::to_vec(&body).unwrap_or_default()));
    *response.status_mut() = StatusCode::from_u16(err.status()).unwrap_or(StatusCode::BAD_GATEWAY);
    let headers = response.headers_mut();
    headers.insert("content-type", HeaderValue::from_static("application/json"));
    headers.insert(ERROR_HEADER, HeaderValue::from_static("1"));
    headers.insert("cache-control", HeaderValue::from_static("no-store"));
    response
}

fn json_response<T: Serialize>(value: &T) -> Response<Body> {
    let mut response = Response::new(full(serde_json::to_vec(value).unwrap_or_default()));
    response.headers_mut().insert("content-type", HeaderValue::from_static("application/json"));
    response.headers_mut().insert("cache-control", HeaderValue::from_static("no-store"));
    response
}

fn header<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

/// The request's `Origin` when it is one of the app's.
fn app_origin(headers: &HeaderMap) -> Option<HeaderValue> {
    let origin = header(headers, "origin")?;
    APP_ORIGINS.contains(&origin).then(|| HeaderValue::from_str(origin).ok()).flatten()
}

fn with_cors(mut response: Response<Body>, origin: Option<HeaderValue>) -> Response<Body> {
    let headers = response.headers_mut();
    if let Some(origin) = origin {
        headers.insert("access-control-allow-origin", origin);
        headers.insert(
            "access-control-expose-headers",
            HeaderValue::from_static("retry-after, www-authenticate, x-veyltrace-link-error, content-type"),
        );
    }
    headers.append("vary", HeaderValue::from_static("Origin"));
    response
}

fn preflight(req: &Request<Incoming>, origin: Option<HeaderValue>) -> Response<Body> {
    let mut response = Response::new(full(Bytes::new()));
    *response.status_mut() = StatusCode::NO_CONTENT;
    if origin.is_some() {
        let headers = response.headers_mut();
        headers.insert("access-control-allow-methods", HeaderValue::from_static("GET, POST"));
        if let Some(asked) = req.headers().get("access-control-request-headers") {
            headers.insert("access-control-allow-headers", asked.clone());
        }
        headers.insert("access-control-max-age", HeaderValue::from_static("600"));
    }
    with_cors(response, origin)
}

async fn handle(req: Request<Incoming>, shared: Arc<Shared>) -> Result<Response<Body>, Infallible> {
    let origin = app_origin(req.headers());
    if req.method() == Method::OPTIONS && req.headers().contains_key("access-control-request-method") {
        return Ok(preflight(&req, origin));
    }
    let response = match route(req, &shared).await {
        Ok(response) => response,
        Err(err) => error_response(&err),
    };
    Ok(with_cors(response, origin))
}

fn target_and_pin(headers: &HeaderMap) -> Result<(Target, Option<[u8; 32]>), LinkError> {
    let raw = header(headers, TARGET_HEADER).ok_or_else(|| LinkError::BadTarget("no target".to_owned()))?;
    let target = tls::parse_target(raw)?;
    let pin = match header(headers, PIN_HEADER) {
        None => None,
        Some(text) => Some(tls::parse_pin(text).ok_or_else(|| LinkError::BadTarget("bad pin".to_owned()))?),
    };
    Ok((target, pin))
}

async fn route(req: Request<Incoming>, shared: &Shared) -> Result<Response<Body>, LinkError> {
    let key = header(req.headers(), KEY_HEADER).unwrap_or("");
    if !same(key.as_bytes(), shared.key.as_bytes()) {
        return Err(LinkError::LinkKey);
    }
    let path = req.uri().path().to_owned();
    match (req.method().clone(), path.as_str()) {
        (Method::GET, "/__veyltrace/peer") => {
            let (target, _) = target_and_pin(req.headers())?;
            let found = tls::peer_fingerprint(&target).await?;
            Ok(json_response(&serde_json::json!({ "fingerprint": found })))
        }
        (Method::GET, "/__veyltrace/watch") => Ok(json_response(&shared.control.watch_status())),
        (Method::POST, "/__veyltrace/watch") => {
            let body = Limited::new(req.into_body(), CONTROL_BODY_MAX)
                .collect()
                .await
                .map_err(|_| LinkError::BadTarget("the request body is too large".to_owned()))?
                .to_bytes();
            let request: WatchRequest = serde_json::from_slice(&body)
                .map_err(|e| LinkError::BadTarget(format!("bad watch request: {e}")))?;
            let control = shared.control.clone();
            let status = tokio::task::spawn_blocking(move || control.set_watch(request))
                .await
                .map_err(|e| LinkError::BadTarget(e.to_string()))?
                .map_err(LinkError::BadTarget)?;
            Ok(json_response(&status))
        }
        (_, p) if p.starts_with("/__veyltrace/") => Err(LinkError::BadTarget(format!("no link route {p}"))),
        _ => forward(req).await,
    }
}

/// Send one request to the target over a fresh connection and stream its answer back.
async fn forward(req: Request<Incoming>) -> Result<Response<Body>, LinkError> {
    let (target, pin) = target_and_pin(req.headers())?;
    let (mut parts, body) = req.into_parts();
    let path = parts.uri.path_and_query().map(|p| p.as_str().to_owned()).unwrap_or_else(|| "/".to_owned());
    parts.uri = path.parse().map_err(|_| LinkError::BadTarget("bad path".to_owned()))?;
    for name in DROPPED {
        parts.headers.remove(name);
    }
    let stale: Vec<HeaderName> =
        parts.headers.keys().filter(|k| k.as_str().starts_with("sec-fetch-")).cloned().collect();
    for name in stale {
        parts.headers.remove(name);
    }
    let authority = HeaderValue::from_str(&target.authority())
        .map_err(|_| LinkError::BadTarget("bad host".to_owned()))?;
    parts.headers.insert("host", authority);
    let response = send(&target, pin, Request::from_parts(parts, body)).await?;
    Ok(response.map(|b| b.boxed()))
}

/// One HTTP/1.1 exchange with the target (also used by the alert watcher).
pub async fn send<B>(
    target: &Target,
    pin: Option<[u8; 32]>,
    request: Request<B>,
) -> Result<Response<Incoming>, LinkError>
where
    B: hyper::body::Body + Send + 'static,
    B::Data: Send,
    B::Error: Into<Box<dyn std::error::Error + Send + Sync>>,
{
    let stream = tls::connect(target, pin).await?;
    let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .map_err(|e| LinkError::Unreachable(e.to_string()))?;
    tokio::spawn(async move {
        let _ = connection.await;
    });
    sender.send_request(request).await.map_err(|e| LinkError::Unreachable(e.to_string()))
}

#[cfg(test)]
mod tests;
