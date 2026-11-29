//! A loopback-only HTTP/1.0 GET, enough to poll the engine's `/api/v1/health`.
//!
//! The shell talks to exactly one server, on 127.0.0.1, for a few small JSON bodies. A client
//! library with TLS, pools and DNS would be all cost and no use here.

use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

#[derive(Debug, PartialEq, Eq)]
pub struct Response {
    pub status: u16,
    pub body: Vec<u8>,
}

/// GET `path` from `127.0.0.1:port`. HTTP/1.0 asks the server to close the connection after
/// the response and to send no chunked encoding, so reading to the end is the whole body.
pub fn get(port: u16, path: &str, timeout: Duration) -> io::Result<Response> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    let request = format!(
        "GET {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nAccept: application/json\r\nUser-Agent: veyltrace-app\r\n\r\n"
    );
    stream.write_all(request.as_bytes())?;
    let mut raw = Vec::new();
    stream.take(MAX_RESPONSE_BYTES).read_to_end(&mut raw)?;
    parse(&raw)
}

/// The health body is a few hundred bytes; anything this large is not our gateway.
const MAX_RESPONSE_BYTES: u64 = 1 << 20;

/// Split a raw HTTP response into its status code and body.
pub fn parse(raw: &[u8]) -> io::Result<Response> {
    let bad = |what: &str| io::Error::new(io::ErrorKind::InvalidData, format!("bad HTTP response: {what}"));
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").ok_or_else(|| bad("no header end"))?;
    let head = std::str::from_utf8(&raw[..split]).map_err(|_| bad("header is not UTF-8"))?;
    let status_line = head.lines().next().unwrap_or_default();
    let mut parts = status_line.split_whitespace();
    let version = parts.next().unwrap_or_default();
    if !version.starts_with("HTTP/") {
        return Err(bad("no status line"));
    }
    let status =
        parts.next().and_then(|code| code.parse::<u16>().ok()).ok_or_else(|| bad("no status code"))?;
    Ok(Response { status, body: raw[split + 4..].to_vec() })
}

/// True when the body is the gateway's health envelope (a JSON object with a `status` field).
pub fn is_health_body(body: &[u8]) -> bool {
    serde_json::from_slice::<serde_json::Value>(body)
        .ok()
        .is_some_and(|value| value.get("status").is_some_and(serde_json::Value::is_string))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    #[test]
    fn parses_status_and_body() {
        let raw = b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\n\r\n{\"status\":\"ok\"}";
        let response = parse(raw).unwrap();
        assert_eq!(response.status, 200);
        assert!(is_health_body(&response.body));
    }

    #[test]
    fn rejects_garbage() {
        assert!(parse(b"hello").is_err());
        assert!(parse(b"SSH-2.0-OpenSSH\r\n\r\n").is_err());
        assert!(parse(b"HTTP/1.1 abc\r\n\r\n").is_err());
    }

    #[test]
    fn health_body_needs_a_status_string() {
        assert!(!is_health_body(b"<html></html>"));
        assert!(!is_health_body(b"{\"detail\":\"Not Found\"}"));
        assert!(!is_health_body(b"{\"status\":200}"));
        assert!(is_health_body(b"{\"status\":\"degraded\",\"version\":\"1.0.0\"}"));
    }

    #[test]
    fn gets_from_a_local_server() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let server = thread::spawn(move || {
            let (mut conn, _) = listener.accept().unwrap();
            let mut buf = [0u8; 1024];
            let n = conn.read(&mut buf).unwrap();
            let request = String::from_utf8_lossy(&buf[..n]).to_string();
            conn.write_all(b"HTTP/1.0 200 OK\r\n\r\n{\"status\":\"ok\"}").unwrap();
            request
        });
        let response = get(port, "/api/v1/health", Duration::from_secs(5)).unwrap();
        assert_eq!(response.status, 200);
        assert!(is_health_body(&response.body));
        let request = server.join().unwrap();
        assert!(request.starts_with("GET /api/v1/health HTTP/1.0\r\n"));
        assert!(request.contains(&format!("Host: 127.0.0.1:{port}\r\n")));
    }

    #[test]
    fn refused_connection_is_an_error() {
        let port = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap().local_addr().unwrap().port();
        assert!(get(port, "/", Duration::from_millis(500)).is_err());
    }
}
