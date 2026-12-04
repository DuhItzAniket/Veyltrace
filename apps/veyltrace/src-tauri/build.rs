/// The variable the Tauri CLI signs updater artifacts with (a minisign private key). Only its
/// presence matters here: the value is never read into the build, printed or embedded.
const SIGNING_KEY_ENV: &str = "TAURI_SIGNING_PRIVATE_KEY";

fn main() {
    // The runtime folder is named after the target triple (scripts/build_runtime.py); debug builds
    // look for it next to this crate, so the triple is baked in at compile time.
    let target = std::env::var("TARGET").expect("cargo sets TARGET for build scripts");
    println!("cargo:rustc-env=VT_TARGET_TRIPLE={target}");
    // Desktop updates (#685, ADR 20261205): on only in a build made with the updater signing key in
    // its environment, which is how a signed release is built (README, "Signing"). Any other build
    // (development, CI without the secret, a release built without the key) cannot update itself,
    // and its Updates window says so. `var_os` and `is_empty` look at the key without copying it.
    println!("cargo::rustc-check-cfg=cfg(veyltrace_updates)");
    println!("cargo:rerun-if-env-changed={SIGNING_KEY_ENV}");
    if std::env::var_os(SIGNING_KEY_ENV).is_some_and(|key| !key.is_empty()) {
        println!("cargo:rustc-cfg=veyltrace_updates");
    }
    // The Android QR scanner is the app's own plugin (`ScannerPlugin.kt`, #685): zxing-cpp and
    // CameraX, no Play services or ML Kit. Its commands get permissions here so the mobile
    // capability can allow exactly them; the Rust side has no handlers, so the calls go to the
    // Kotlin plugin.
    let scanner = tauri_build::InlinedPlugin::new().commands(&[
        "scan",
        "cancel",
        "check_permissions",
        "request_permissions",
    ]);
    // The Android token vault (`VaultPlugin.kt`, #685 Phase 3): the console loads, saves and clears
    // the device token there instead of in webview storage. Kotlin only, like the scanner.
    let vault = tauri_build::InlinedPlugin::new().commands(&["load", "save", "clear"]);
    tauri_build::try_build(
        tauri_build::Attributes::new().plugin("veyltrace-scanner", scanner).plugin("veyltrace-vault", vault),
    )
    .expect("tauri build");
}
