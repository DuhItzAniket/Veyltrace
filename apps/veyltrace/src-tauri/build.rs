fn main() {
    // The runtime folder is named after the target triple (scripts/build_runtime.py); debug builds
    // look for it next to this crate, so the triple is baked in at compile time.
    let target = std::env::var("TARGET").expect("cargo sets TARGET for build scripts");
    println!("cargo:rustc-env=VT_TARGET_TRIPLE={target}");
    tauri_build::build();
}
