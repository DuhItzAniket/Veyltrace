//! Targets, certificate pinning and connections of the phone app's forwarder (#685).
//!
//! A target is the paired gateway's origin, `https://host:port` (or `http://` on loopback only, for
//! `adb reverse`). With a pin (the 64-hex SHA-256 of the gateway's certificate, from the pairing QR
//! code) the TLS handshake accepts exactly that certificate, whatever its name, issuer or dates:
//! the gateway's certificate is self-signed, and the pin is what was trusted at pairing. The
//! handshake signature is still checked against the certificate's key, so a copied certificate
//! without its private key does not pass. Without a pin the Mozilla CA roots apply (a gateway
//! behind `tailscale serve` or a proxy with a public certificate).

use std::fmt;
use std::net::IpAddr;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{verify_tls12_signature, verify_tls13_signature, CryptoProvider};
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{DigitallySignedStruct, SignatureScheme};
use tokio::io::{AsyncRead, AsyncWrite};
use tokio::net::TcpStream;
use tokio_rustls::TlsConnector;

/// How long a TCP connect or a TLS handshake may take (a priori: a LAN or tailnet answers in far
/// less; a gateway that is off should be reported quickly).
pub const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);
/// Marker of the pin refusal inside rustls' error, so it can be told apart from other TLS errors.
const PIN_MISMATCH: &str = "veyltrace: certificate does not match the paired fingerprint";
const PEER_SEEN: &str = "veyltrace: certificate captured";

/// What went wrong between the app and the gateway, with the code the console shows.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LinkError {
    /// The gateway's certificate is not the one paired: someone in between, or a new certificate.
    PinMismatch,
    TlsFailed(String),
    Unreachable(String),
    /// `http://` to anything but this phone's own loopback (plain HTTP is loopback only).
    PlainHttpRefused,
    BadTarget(String),
    /// A request without this launch's key: not from the app's own console.
    LinkKey,
}

impl LinkError {
    pub fn code(&self) -> &'static str {
        match self {
            Self::PinMismatch => "pin_mismatch",
            Self::TlsFailed(_) => "tls_failed",
            Self::Unreachable(_) => "unreachable",
            Self::PlainHttpRefused => "plain_http_refused",
            Self::BadTarget(_) => "bad_target",
            Self::LinkKey => "link_key",
        }
    }

    pub fn status(&self) -> u16 {
        if matches!(self, Self::LinkKey) {
            403
        } else {
            502
        }
    }
}

impl fmt::Display for LinkError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::PinMismatch => f.write_str(
                "the server's certificate is not the one this phone paired with; pair again if the server's certificate was renewed",
            ),
            Self::TlsFailed(why) => write!(f, "the secure connection failed: {why}"),
            Self::Unreachable(why) => write!(f, "can't reach the server: {why}"),
            Self::PlainHttpRefused => {
                f.write_str("plain http:// is allowed only to this phone's own 127.0.0.1 (adb reverse); use https://")
            }
            Self::BadTarget(why) => write!(f, "not a server address: {why}"),
            Self::LinkKey => f.write_str("this request did not come from the app's own console"),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Scheme {
    Http,
    Https,
}

/// A gateway origin: scheme, host (no brackets) and port.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Target {
    pub scheme: Scheme,
    pub host: String,
    pub port: u16,
}

impl Target {
    /// `Host` header value: `host:port`, IPv6 in brackets.
    pub fn authority(&self) -> String {
        if self.host.contains(':') {
            format!("[{}]:{}", self.host, self.port)
        } else {
            format!("{}:{}", self.host, self.port)
        }
    }
}

/// Whether a host names this device itself: `localhost`, 127.0.0.0/8 or ::1.
pub fn is_loopback(host: &str) -> bool {
    host.eq_ignore_ascii_case("localhost")
        || host.parse::<IpAddr>().map(|ip| ip.is_loopback()).unwrap_or(false)
}

/// Parse `http(s)://host[:port]` with nothing after it (a trailing `/` is fine).
pub fn parse_target(raw: &str) -> Result<Target, LinkError> {
    let bad = |why: &str| LinkError::BadTarget(why.to_owned());
    let (scheme, rest) = if let Some(rest) = raw.strip_prefix("https://") {
        (Scheme::Https, rest)
    } else if let Some(rest) = raw.strip_prefix("http://") {
        (Scheme::Http, rest)
    } else {
        return Err(bad("it must start with https:// or http://"));
    };
    let rest = rest.strip_suffix('/').unwrap_or(rest);
    if rest.is_empty() || rest.contains(['/', '?', '#', '@', ' ']) {
        return Err(bad("only scheme, host and port are allowed"));
    }
    let (host, port) = if let Some(inner) = rest.strip_prefix('[') {
        let (host, after) = inner.split_once(']').ok_or_else(|| bad("unclosed ["))?;
        (host, after.strip_prefix(':'))
    } else {
        match rest.rsplit_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (rest, None),
        }
    };
    if host.is_empty() {
        return Err(bad("no host"));
    }
    let port = match port {
        Some(text) => text.parse::<u16>().ok().filter(|p| *p != 0).ok_or_else(|| bad("bad port"))?,
        None if scheme == Scheme::Https => 443,
        None => 80,
    };
    if scheme == Scheme::Http && !is_loopback(host) {
        return Err(LinkError::PlainHttpRefused);
    }
    Ok(Target { scheme, host: host.to_ascii_lowercase(), port })
}

/// A pin: 64 hex digits, any case.
pub fn parse_pin(raw: &str) -> Option<[u8; 32]> {
    let raw = raw.trim();
    if raw.len() != 64 {
        return None;
    }
    let mut out = [0u8; 32];
    for (i, chunk) in raw.as_bytes().chunks(2).enumerate() {
        let text = std::str::from_utf8(chunk).ok()?;
        out[i] = u8::from_str_radix(text, 16).ok()?;
    }
    Some(out)
}

/// SHA-256 of a certificate's DER bytes, as 64 lower-case hex digits.
pub fn fingerprint(der: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, der).as_ref().iter().map(|b| format!("{b:02x}")).collect()
}

/// The ring provider. rustls 0.23.48 deprecates it for lacking post-quantum key exchange; its
/// replacement, aws-lc-rs, needs CMake and NASM to cross-compile for Android and iOS. The gateway's
/// OpenSSL negotiates X25519 or P-256 with ring, and the pin, not the key exchange, is what this
/// link adds, so ring stays (revisit when aws-lc-rs builds with the NDK alone).
#[allow(deprecated)] // reason: above
pub fn provider() -> Arc<CryptoProvider> {
    Arc::new(rustls::crypto::ring::default_provider())
}

/// Accepts exactly the pinned certificate (module docstring).
#[derive(Debug)]
struct PinVerifier {
    pin: [u8; 32],
    provider: Arc<CryptoProvider>,
}

impl ServerCertVerifier for PinVerifier {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp: &[u8],
        _now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        let digest = ring::digest::digest(&ring::digest::SHA256, end_entity.as_ref());
        if digest.as_ref() == self.pin {
            Ok(ServerCertVerified::assertion())
        } else {
            Err(rustls::Error::General(PIN_MISMATCH.to_owned()))
        }
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

/// Records the server's certificate and then aborts the handshake: nothing is ever sent to a
/// server reached this way. For the manual pairing step that shows a fingerprint to compare.
#[derive(Debug)]
struct PeerCapture {
    seen: Arc<Mutex<Option<String>>>,
    provider: Arc<CryptoProvider>,
}

impl ServerCertVerifier for PeerCapture {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp: &[u8],
        _now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        if let Ok(mut slot) = self.seen.lock() {
            *slot = Some(fingerprint(end_entity.as_ref()));
        }
        Err(rustls::Error::General(PEER_SEEN.to_owned()))
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(message, cert, dss, &self.provider.signature_verification_algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider.signature_verification_algorithms.supported_schemes()
    }
}

/// A byte stream to the gateway, plain (loopback) or TLS.
pub trait Stream: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Stream for T {}

fn server_name(host: &str) -> Result<ServerName<'static>, LinkError> {
    if let Ok(ip) = host.parse::<IpAddr>() {
        return Ok(ServerName::IpAddress(ip.into()));
    }
    ServerName::try_from(host.to_owned())
        .map_err(|_| LinkError::BadTarget(format!("{host} is not a host name")))
}

async fn tcp(target: &Target) -> Result<TcpStream, LinkError> {
    let addr = (target.host.as_str(), target.port);
    match tokio::time::timeout(CONNECT_TIMEOUT, TcpStream::connect(addr)).await {
        Ok(Ok(stream)) => {
            let _ = stream.set_nodelay(true);
            Ok(stream)
        }
        Ok(Err(err)) => Err(LinkError::Unreachable(err.to_string())),
        Err(_) => Err(LinkError::Unreachable(format!("no answer within {} s", CONNECT_TIMEOUT.as_secs()))),
    }
}

fn tls_error(err: &std::io::Error) -> LinkError {
    let inner = err.get_ref().and_then(|e| e.downcast_ref::<rustls::Error>());
    match inner {
        Some(rustls::Error::General(text)) if text == PIN_MISMATCH => LinkError::PinMismatch,
        Some(other) => LinkError::TlsFailed(other.to_string()),
        None => LinkError::TlsFailed(err.to_string()),
    }
}

fn client_config(pin: Option<[u8; 32]>) -> rustls::ClientConfig {
    let provider = provider();
    let builder = rustls::ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()
        .expect("ring supports the default TLS versions");
    match pin {
        Some(pin) => builder
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(PinVerifier { pin, provider }))
            .with_no_client_auth(),
        None => {
            let roots = rustls::RootCertStore { roots: webpki_roots::TLS_SERVER_ROOTS.to_vec() };
            builder.with_root_certificates(roots).with_no_client_auth()
        }
    }
}

/// Open a connection to the target: TLS (pinned, or CA-checked without a pin) for https, plain
/// TCP for loopback http.
pub async fn connect(target: &Target, pin: Option<[u8; 32]>) -> Result<Box<dyn Stream>, LinkError> {
    let stream = tcp(target).await?;
    if target.scheme == Scheme::Http {
        return Ok(Box::new(stream));
    }
    let connector = TlsConnector::from(Arc::new(client_config(pin)));
    let name = server_name(&target.host)?;
    match tokio::time::timeout(CONNECT_TIMEOUT, connector.connect(name, stream)).await {
        Ok(Ok(tls)) => Ok(Box::new(tls)),
        Ok(Err(err)) => Err(tls_error(&err)),
        Err(_) => Err(LinkError::TlsFailed("the handshake did not finish".to_owned())),
    }
}

/// The fingerprint of the certificate an https target presents; the handshake is aborted, so no
/// request is ever sent (manual pairing, module docstring).
pub async fn peer_fingerprint(target: &Target) -> Result<String, LinkError> {
    if target.scheme != Scheme::Https {
        return Err(LinkError::BadTarget("only an https:// server has a certificate".to_owned()));
    }
    let stream = tcp(target).await?;
    let seen = Arc::new(Mutex::new(None));
    let provider = provider();
    let config = rustls::ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()
        .expect("ring supports the default TLS versions")
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(PeerCapture { seen: seen.clone(), provider }))
        .with_no_client_auth();
    let name = server_name(&target.host)?;
    let _ = tokio::time::timeout(CONNECT_TIMEOUT, TlsConnector::from(Arc::new(config)).connect(name, stream))
        .await;
    let found = seen.lock().ok().and_then(|slot| slot.clone());
    found.ok_or_else(|| LinkError::TlsFailed("the server presented no certificate".to_owned()))
}
