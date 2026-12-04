/// The switch that turns desktop updates on, `1` or unset. Not the signing key itself: Cargo keeps
/// the value of every variable a build script names in `rerun-if-env-changed` in plain text under
/// `target/` (the build script's fingerprint), so this script never names the key (#685 review).
/// `pnpm bundle` (scripts/bundle.mjs) sets it exactly when `TAURI_SIGNING_PRIVATE_KEY` is set.
const UPDATER_FLAG_ENV: &str = "VEYLTRACE_UPDATER";

fn main() {
    // The runtime folder is named after the target triple (scripts/build_runtime.py); debug builds
    // look for it next to this crate, so the triple is baked in at compile time.
    let target = std::env::var("TARGET").expect("cargo sets TARGET for build scripts");
    println!("cargo:rustc-env=VT_TARGET_TRIPLE={target}");
    // Desktop updates (#685, ADR 20261205): on only in a build that `pnpm bundle` made with the
    // updater signing key in its environment (it then sets VEYLTRACE_UPDATER=1), which is how a
    // signed release is built (README, "Signing"). Any other build (development, CI without the
    // secret, a release built without the key) cannot update itself, and its Updates window says so.
    println!("cargo::rustc-check-cfg=cfg(veyltrace_updates)");
    println!("cargo:rerun-if-env-changed={UPDATER_FLAG_ENV}");
    if std::env::var(UPDATER_FLAG_ENV).is_ok_and(|flag| flag == "1") {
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
