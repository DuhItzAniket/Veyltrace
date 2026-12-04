//! Tests of the pinning forwarder (#685): a real TLS server on loopback with a throw-away
//! self-signed certificate, and the forwarder in front of it.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use http_body_util::Full;
use hyper::service::service_fn;
use hyper::{Request, Response};
use hyper_util::rt::TokioIo;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio_rustls::TlsAcceptor;

use super::tls::{self, LinkError, Scheme};
use super::watch::{notification_id, Notifier, SseParser, WatchRequest, WatchStatus, Watcher};
use super::{device_model_name, start, Control, Link};

fn runtime() -> tokio::runtime::Runtime {
    tokio::runtime::Builder::new_multi_thread().enable_all().worker_threads(2).build().unwrap()
}

/// A TLS server answering every request with its method, path and selected headers as JSON;
/// `/api/v1/live/events` streams one alert. Returns its port and certificate fingerprint.
async fn tls_server() -> (u16, String) {
    let cert =
        rcgen::generate_simple_self_signed(vec!["localhost".to_owned(), "127.0.0.1".to_owned()]).unwrap();
    let der = cert.cert.der().to_vec();
    let fingerprint = tls::fingerprint(&der);
    let key = PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(cert.signing_key.serialize_der()));
    let config = rustls::ServerConfig::builder_with_provider(tls::provider())
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![CertificateDer::from(der)], key)
        .unwrap();
    let acceptor = TlsAcceptor::from(Arc::new(config));
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    tokio::spawn(async move {
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            let acceptor = acceptor.clone();
            tokio::spawn(async move {
                let Ok(tls) = acceptor.accept(stream).await else { return };
                let service = service_fn(|req: Request<hyper::body::Incoming>| async move {
                    let seen =
                        |name: &str| req.headers().get(name).and_then(|v| v.to_str().ok()).map(str::to_owned);
                    if req.uri().path() == "/api/v1/live/events" {
                        if seen("authorization").as_deref() != Some("Bearer good") {
                            return Ok::<_, std::convert::Infallible>(
                                Response::builder().status(401).body(Full::new(bytes::Bytes::new())).unwrap(),
                            );
                        }
                        let text = ": live events\n\nid: 7\nevent: alert_fired\ndata: {\"entry_services\": [\"frontend\"], \"signal\": \"error_rate\", \"t_alert_ns\": 1764806400000000000}\n\n";
                        return Ok(Response::new(Full::new(bytes::Bytes::from(text))));
                    }
                    let body = serde_json::json!({
                        "method": req.method().as_str(), "path": req.uri().to_string(),
                        "host": seen("host"), "origin": seen("origin"), "link": seen("x-veyltrace-link"),
                        "pin": seen("x-veyltrace-pin"), "target": seen("x-veyltrace-target"),
                        "authorization": seen("authorization"), "fetch_site": seen("sec-fetch-site"),
                    });
                    Ok(Response::new(Full::new(bytes::Bytes::from(body.to_string()))))
                });
                let _ = hyper::server::conn::http1::Builder::new()
                    .serve_connection(TokioIo::new(tls), service)
                    .await;
            });
        }
    });
    (port, fingerprint)
}

struct NoControl;

impl Control for NoControl {
    fn watch_status(&self) -> WatchStatus {
        WatchStatus {
            enabled: false,
            background: false,
            state: "off",
            notifications: "unknown".to_owned(),
            background_supported: false,
            last_alert: None,
        }
    }

    fn set_watch(&self, _request: WatchRequest) -> Result<WatchStatus, String> {
        Ok(self.watch_status())
    }
}

/// A raw HTTP/1.1 request to the forwarder; returns status and body.
async fn raw(port: u16, request: &str) -> (u16, String) {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
    stream.write_all(request.as_bytes()).await.unwrap();
    let mut out = Vec::new();
    stream.read_to_end(&mut out).await.unwrap();
    let text = String::from_utf8_lossy(&out).to_string();
    let status = text.split(' ').nth(1).and_then(|s| s.parse().ok()).unwrap_or(0);
    let body = text.split_once("\r\n\r\n").map(|(_, b)| b.to_owned()).unwrap_or_default();
    (status, body)
}

fn link_key(link: &Link) -> String {
    let script = link.script("android", None);
    let start = script.find("\"key\":\"").unwrap() + 7;
    script[start..start + 64].to_owned()
}

fn request(link: &Link, key: &str, target: &str, pin: Option<&str>, extra: &str) -> String {
    let pin = pin.map(|p| format!("x-veyltrace-pin: {p}\r\n")).unwrap_or_default();
    format!(
        "GET /api/v1/datasets?x=1 HTTP/1.1\r\nhost: 127.0.0.1:{}\r\nx-veyltrace-link: {key}\r\nx-veyltrace-target: {target}\r\n{pin}authorization: Bearer t\r\norigin: http://tauri.localhost\r\nsec-fetch-site: cross-site\r\n{extra}connection: close\r\n\r\n",
        link.port
    )
}

#[test]
fn the_pinned_certificate_is_accepted_and_link_headers_are_stripped() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let key = link_key(&link);
    let (status, body) = rt.block_on(raw(
        link.port,
        &request(&link, &key, &format!("https://127.0.0.1:{port}"), Some(&pin), ""),
    ));
    assert_eq!(status, 200, "{body}");
    let seen: serde_json::Value = serde_json::from_str(&body).unwrap();
    assert_eq!(seen["path"], "/api/v1/datasets?x=1");
    assert_eq!(seen["host"], format!("127.0.0.1:{port}"));
    assert_eq!(seen["authorization"], "Bearer t");
    for stripped in ["origin", "link", "pin", "target", "fetch_site"] {
        assert!(seen[stripped].is_null(), "{stripped} reached the gateway");
    }
}

#[test]
fn a_wrong_certificate_fingerprint_is_refused() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let key = link_key(&link);
    let first = if pin.starts_with('0') { '1' } else { '0' };
    let wrong = format!("{first}{}", &pin[1..]);
    let (status, body) = rt.block_on(raw(
        link.port,
        &request(&link, &key, &format!("https://127.0.0.1:{port}"), Some(&wrong), ""),
    ));
    assert_eq!(status, 502);
    assert!(body.contains("\"pin_mismatch\""), "{body}");
    assert!(!body.contains("Bearer"));
}

#[test]
fn without_a_pin_a_self_signed_certificate_fails_the_ca_check() {
    let rt = runtime();
    let (port, _) = rt.block_on(tls_server());
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let key = link_key(&link);
    let (status, body) =
        rt.block_on(raw(link.port, &request(&link, &key, &format!("https://127.0.0.1:{port}"), None, "")));
    assert_eq!(status, 502);
    assert!(body.contains("\"tls_failed\""), "{body}");
}

#[test]
fn a_request_without_the_key_is_refused() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let target = format!("https://127.0.0.1:{port}");
    let (status, body) = rt.block_on(raw(link.port, &request(&link, "wrong", &target, Some(&pin), "")));
    assert_eq!(status, 403);
    assert!(body.contains("\"link_key\""));
}

#[test]
fn plain_http_is_forwarded_only_to_loopback() {
    assert!(matches!(tls::parse_target("http://192.168.1.5:8000"), Err(LinkError::PlainHttpRefused)));
    assert!(matches!(tls::parse_target("http://box.lan"), Err(LinkError::PlainHttpRefused)));
    let local = tls::parse_target("http://127.0.0.1:18741").unwrap();
    assert_eq!((local.scheme, local.port), (Scheme::Http, 18741));
    let v6 = tls::parse_target("https://[fe80::1]:8443/").unwrap();
    assert_eq!((v6.host.as_str(), v6.authority()), ("fe80::1", "[fe80::1]:8443".to_owned()));
    for bad in ["ftp://x", "https://", "https://h/path", "https://h:0", "https://u@h", "https://h:99999"] {
        assert!(tls::parse_target(bad).is_err(), "{bad}");
    }
    assert_eq!(tls::parse_target("https://Box.Lan").unwrap().port, 443);
}

#[test]
fn pins_parse_as_64_hex() {
    assert!(tls::parse_pin(&"ab".repeat(32)).is_some());
    assert!(tls::parse_pin(&"AB".repeat(32)).is_some());
    assert!(tls::parse_pin("abc").is_none());
    assert!(tls::parse_pin(&"zz".repeat(32)).is_none());
}

#[test]
fn preflights_are_answered_for_app_origins_only() {
    let rt = runtime();
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let ask = |origin: &str| {
        format!(
            "OPTIONS /api/v1/devices HTTP/1.1\r\nhost: x\r\norigin: {origin}\r\naccess-control-request-method: GET\r\naccess-control-request-headers: x-veyltrace-link\r\nconnection: close\r\n\r\n"
        )
    };
    let read = |port: u16, req: String| async move {
        let mut stream = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        stream.write_all(req.as_bytes()).await.unwrap();
        let mut out = String::new();
        stream.read_to_string(&mut out).await.unwrap();
        out.to_ascii_lowercase()
    };
    let app = rt.block_on(read(link.port, ask("http://tauri.localhost")));
    assert!(app.contains("access-control-allow-origin: http://tauri.localhost"), "{app}");
    assert!(app.contains("access-control-allow-headers: x-veyltrace-link"));
    let web = rt.block_on(read(link.port, ask("https://evil.example")));
    assert!(!web.contains("access-control-allow-origin"), "{web}");
}

#[test]
fn peer_fingerprint_reads_the_certificate_without_sending_a_request() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let target = tls::parse_target(&format!("https://127.0.0.1:{port}")).unwrap();
    assert_eq!(rt.block_on(tls::peer_fingerprint(&target)).unwrap(), pin);
}

#[test]
fn the_init_script_freezes_the_link_values() {
    let rt = runtime();
    let link = start(rt.handle(), Arc::new(NoControl)).unwrap();
    let script = link.script("ios", None);
    assert!(script.contains("__VEYLTRACE_LINK__") && script.contains("writable: false"));
    assert!(script.contains(&format!("\"port\":{}", link.port)) && script.contains("\"platform\":\"ios\""));
    assert!(!script.contains("\"device\""));
    assert_eq!(link_key(&link).len(), 64);
    // The model name travels as a JSON string, quotes and all.
    let android = link.script("android", Some("Moto \"g35\" 5G"));
    assert!(android.contains(r#""device":"Moto \"g35\" 5G""#), "{android}");
}

#[test]
fn the_default_device_name_is_the_readable_phone_model() {
    // Lead decision (#685): the model from Build.MANUFACTURER and Build.MODEL, never the name the
    // person gave the phone; the maker is dropped when the model already names it.
    let cases = [
        (("motorola", "moto g35 5G"), Some("Moto g35 5G")),
        (("samsung", "SM-S911B"), Some("Samsung SM-S911B")),
        (("Google", "Pixel 8"), Some("Google Pixel 8")),
        (("OnePlus", "OnePlus 9"), Some("OnePlus 9")),
        (("Xiaomi", "Redmi Note 12"), Some("Xiaomi Redmi Note 12")),
        (("HUAWEI", "ELE-L29"), Some("HUAWEI ELE-L29")),
        (("", "Pixel 8"), Some("Pixel 8")),
        (
            (
                "  motorola ",
                "  moto  g(7)
",
            ),
            Some("Moto g(7)"),
        ),
        (("Google", ""), None),
        (("Google", "  	 "), None),
    ];
    for ((maker, model), expected) in cases {
        assert_eq!(device_model_name(maker, model).as_deref(), expected, "{maker:?} {model:?}");
    }
    let long = "x".repeat(200);
    assert_eq!(device_model_name("", &long).map(|n| n.chars().count()), Some(64));
}

#[test]
fn sse_parser_handles_split_chunks_and_comments() {
    let mut parser = SseParser::default();
    assert!(parser.push(b": keep-alive\n\nid: 3\nevent: alert_").is_empty());
    let events = parser.push(b"fired\ndata: {\"a\":1}\n\n");
    assert_eq!(events.len(), 1);
    assert_eq!((events[0].event.as_str(), events[0].id.as_deref()), ("alert_fired", Some("3")));
    assert_eq!(events[0].data, "{\"a\":1}");
}

#[test]
fn sse_parser_keeps_split_line_ends_and_characters_whole() {
    // Review of #685: a "\r\n" split across reads made two line ends, and a UTF-8 character split
    // across reads was decoded per read.
    let mut parser = SseParser::default();
    let text = "event: alert_fired\r\ndata: caf\u{e9}\r\n\r\n".as_bytes();
    let cut = text.iter().position(|b| *b == 0xc3).unwrap() + 1; // inside the e-acute's two bytes
    assert!(parser.push(&text[..cut]).is_empty());
    let events = parser.push(&text[cut..]);
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].data, "caf\u{e9}");
    let mut split = SseParser::default();
    assert!(split.push(b"event: x\r").is_empty());
    assert!(split.push(b"\ndata: 1\r").is_empty());
    assert_eq!(split.push(b"\n\r\n").len(), 1);
}

struct Recorder(Mutex<Vec<(String, String)>>, Mutex<Vec<i32>>);

impl Recorder {
    fn new() -> Arc<Self> {
        Arc::new(Self(Mutex::new(Vec::new()), Mutex::new(Vec::new())))
    }
}

impl Notifier for Recorder {
    fn notify(&self, id: i32, title: &str, body: &str) {
        self.0.lock().unwrap().push((title.to_owned(), body.to_owned()));
        self.1.lock().unwrap().push(id);
    }
}

#[test]
fn the_watcher_notifies_an_alert_and_stops_when_refused() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let recorder = Recorder::new();
    let watcher = Watcher::new(rt.handle().clone(), recorder.clone());
    let mut req = WatchRequest {
        enabled: true,
        background: false,
        target: format!("https://127.0.0.1:{port}"),
        pin: Some(pin),
        token: "good".to_owned(),
    };
    watcher.start(&req).unwrap();
    let waited = wait_for(|| !recorder.0.lock().unwrap().is_empty());
    assert!(waited, "no notification");
    let first = recorder.0.lock().unwrap()[0].clone();
    assert_eq!(first.0, "Veyltrace alert");
    assert!(first.1.contains("frontend") && first.1.contains("error_rate"));
    assert_eq!(watcher.last_alert().as_deref(), Some("2025-12-04T00:00:00Z"));
    watcher.stop();
    assert_eq!(watcher.state(), "off");
    req.token = "revoked".to_owned();
    watcher.start(&req).unwrap();
    assert!(wait_for(|| watcher.state() == "refused"), "state {}", watcher.state());
    assert!(recorder.0.lock().unwrap().iter().any(|(t, _)| t == "Veyltrace alerts stopped"));
    req.pin = Some("12".to_owned());
    assert!(watcher.start(&req).is_err());
}

#[test]
fn the_refused_hook_runs_once_on_a_401() {
    // Review of #685: after a 401 the watcher stopped, but the Android foreground service kept
    // running and watch.json still said enabled. The shell now stops both from this hook.
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let recorder = Recorder::new();
    let watcher = Watcher::new(rt.handle().clone(), recorder.clone());
    let calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let seen = calls.clone();
    let refused_generation = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let seen_generation = refused_generation.clone();
    watcher.on_refused(move |generation| {
        seen_generation.store(generation, std::sync::atomic::Ordering::SeqCst);
        seen.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    });
    let mut req = WatchRequest {
        enabled: true,
        background: true,
        target: format!("https://127.0.0.1:{port}"),
        pin: Some(pin),
        token: "good".to_owned(),
    };
    // An accepted token never runs the hook.
    watcher.start(&req).unwrap();
    assert!(wait_for(|| !recorder.0.lock().unwrap().is_empty()), "no notification");
    assert_eq!(calls.load(std::sync::atomic::Ordering::SeqCst), 0);
    // A refused one runs it exactly once, after the state is `refused`, and does not retry.
    req.token = "revoked".to_owned();
    watcher.start(&req).unwrap();
    assert!(wait_for(|| calls.load(std::sync::atomic::Ordering::SeqCst) > 0), "hook not run");
    assert_eq!(watcher.state(), "refused");
    std::thread::sleep(BACKOFF_GRACE);
    assert_eq!(calls.load(std::sync::atomic::Ordering::SeqCst), 1);
    let stopped = recorder.0.lock().unwrap().iter().filter(|(t, _)| t == "Veyltrace alerts stopped").count();
    assert_eq!(stopped, 1);
    // The hook names the refused watch's generation, which the shell compares with the current
    // one under its lock: once a newer watch starts, that refusal no longer matches.
    let refused = refused_generation.load(std::sync::atomic::Ordering::SeqCst);
    assert_eq!(refused, watcher.generation());
    req.token = "good".to_owned();
    watcher.start(&req).unwrap();
    assert_ne!(refused, watcher.generation());
    req.token = "revoked".to_owned();
    // A watch that was stopped before its refusal arrived does not run the hook.
    watcher.start(&req).unwrap();
    watcher.stop();
    std::thread::sleep(BACKOFF_GRACE);
    assert_eq!(calls.load(std::sync::atomic::Ordering::SeqCst), 1);
    assert_eq!(watcher.state(), "off");
}

#[test]
fn notification_ids_come_from_the_event_key() {
    // Review of #685: ids from a counter restarted at 10000 in every process, so after the app
    // was killed a new alert replaced an older unread one. Ids now come from the event's key.
    assert_eq!(notification_id("alert:1764806400000000000"), notification_id("alert:1764806400000000000"));
    assert_ne!(notification_id("alert:1764806400000000000"), notification_id("alert:1764806460000000000"));
    assert_ne!(notification_id("run:0123456789abcdef"), notification_id("alert:1764806400000000000"));
    for key in ["", "refused", "alert", "run:0123456789abcdef", "alert:-1"] {
        let id = notification_id(key);
        assert!(id >= 10_000, "{key}: {id} is in the foreground service's range");
    }
}

#[test]
fn an_alert_and_its_verdict_use_their_own_ids() {
    let rt = runtime();
    let (port, pin) = rt.block_on(tls_server());
    let recorder = Recorder::new();
    let watcher = Watcher::new(rt.handle().clone(), recorder.clone());
    let req = WatchRequest {
        enabled: true,
        background: false,
        target: format!("https://127.0.0.1:{port}"),
        pin: Some(pin),
        token: "good".to_owned(),
    };
    watcher.start(&req).unwrap();
    assert!(wait_for(|| !recorder.1.lock().unwrap().is_empty()), "no notification");
    watcher.stop();
    let first = recorder.1.lock().unwrap()[0];
    assert_eq!(first, notification_id("alert:1764806400000000000"));
}

/// Longer than the first reconnect back-off (2 s), so a retry after a refusal would be seen.
const BACKOFF_GRACE: Duration = Duration::from_millis(2500);

fn wait_for(mut done: impl FnMut() -> bool) -> bool {
    for _ in 0..100 {
        if done() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}
