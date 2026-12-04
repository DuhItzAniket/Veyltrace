//! Where the desktop app finds the engine and keeps its state.
//!
//! The install directory is read-only in spirit (and on macOS really is), but core writes runs
//! next to the config directory (`runs_root = config_dir.parent / paths.runs`). So the bundled
//! `config/` is copied byte for byte into the app's local data directory, and runs land beside it.
//! Config hashes stay identical to a checkout's, because the copy is exact.

use std::ffi::OsString;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

/// The data root variable core reads (core config.py `DATA_ENV`).
pub const DATA_ENV: &str = "VEYLTRACE_DATA";
/// Developer override: a runtime folder to use instead of the bundled one.
pub const RUNTIME_ENV: &str = "VEYLTRACE_APP_RUNTIME";
/// Core's default data root name under the home directory (core config.py `DEFAULT_DATA_ROOT`).
const DATA_DIRNAME: &str = "veyltrace-data";
/// The runtime ships inside the bundle under this short name: deep site-packages paths under
/// `%LOCALAPPDATA%\Programs\Veyltrace\` must stay below Windows' 260-character MAX_PATH.
pub const RUNTIME_RESOURCE: &str = "py";
/// The console build ships inside the bundle under this name; the gateway serves it.
pub const CONSOLE_RESOURCE: &str = "console";

/// The folder `scripts/build_runtime.py` writes: CPython plus the engine wheels, the
/// byte-identical `config/`, and `BUILD.json`.
#[derive(Clone, Debug)]
pub struct Runtime {
    pub root: PathBuf,
}

impl Runtime {
    pub fn python(&self) -> PathBuf {
        if cfg!(windows) {
            self.root.join("python").join("python.exe")
        } else {
            self.root.join("python").join("bin").join("python3")
        }
    }

    pub fn config(&self) -> PathBuf {
        self.root.join("config")
    }

    pub fn build_info(&self) -> BuildInfo {
        BuildInfo::read(&self.root.join("BUILD.json"))
    }
}

/// What `BUILD.json` records about the runtime (written by scripts/build_runtime.py).
#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct BuildInfo {
    /// What core's `code_commit()` returned in the checkout the runtime was built from:
    /// a bare sha when the tree was clean, `<sha>+dirty.<hex>` otherwise.
    #[serde(default)]
    pub code_commit: String,
    #[serde(default)]
    pub python: PythonInfo,
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
pub struct PythonInfo {
    #[serde(default)]
    pub version: String,
}

impl BuildInfo {
    /// The stamp, or an empty one when the file is missing or unreadable (a dev runtime).
    pub fn read(path: &Path) -> BuildInfo {
        fs::read(path).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default()
    }

    /// The commit for display: "unknown" when the runtime carries no stamp.
    pub fn commit_label(&self) -> &str {
        if self.code_commit.is_empty() {
            "unknown"
        } else {
            &self.code_commit
        }
    }
}

/// Everything the shell needs on disk.
#[derive(Clone, Debug)]
pub struct Layout {
    pub runtime: Runtime,
    /// The built console the gateway serves (`console/dist`).
    pub console: PathBuf,
    /// The app's local data directory: config/, runs/, logs/ and the shell settings live here.
    pub home: PathBuf,
    /// `$VEYLTRACE_DATA` for the engine.
    pub data: PathBuf,
}

impl Layout {
    pub fn logs(&self) -> PathBuf {
        self.home.join("logs")
    }

    pub fn runs(&self) -> PathBuf {
        self.home.join("runs")
    }

    /// The engine's configuration: the byte-identical copy `sync_config` keeps.
    pub fn config(&self) -> PathBuf {
        self.home.join("config")
    }

    pub fn settings_file(&self) -> PathBuf {
        self.home.join("shell.json")
    }
}

/// The runtime folder: the developer override, else the bundled resource, else (debug builds
/// only) the folder build_runtime.py writes next to this crate.
pub fn find_runtime(override_dir: Option<OsString>, resource_dir: Option<&Path>) -> Runtime {
    if let Some(dir) = override_dir.filter(|d| !d.is_empty()) {
        return Runtime { root: PathBuf::from(dir) };
    }
    let bundled = resource_dir.map(|r| r.join(RUNTIME_RESOURCE));
    if cfg!(debug_assertions) && !bundled.as_deref().is_some_and(Path::is_dir) {
        let dev = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("resources")
            .join(concat!("runtime-", env!("VT_TARGET_TRIPLE")));
        return Runtime { root: dev };
    }
    Runtime { root: bundled.unwrap_or_else(|| PathBuf::from(RUNTIME_RESOURCE)) }
}

/// The console build: the bundled resource, else (debug builds only) the repo's console/dist.
/// `\\?\C:\dir` as `C:\dir`. Tauri reports the resource folder as a verbatim path on Windows; the
/// engine prints and compares paths, so it gets the ordinary spelling. Only drive-letter paths
/// shorter than MAX_PATH are shortened; anything else keeps its prefix.
pub fn plain_path(path: PathBuf) -> PathBuf {
    const MAX_PATH: usize = 260;
    let shortened = path.to_str().and_then(|text| text.strip_prefix(r"\\?\")).filter(|rest| {
        let bytes = rest.as_bytes();
        rest.len() < MAX_PATH && bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && &bytes[1..3] == br":\"
    });
    shortened.map(PathBuf::from).unwrap_or(path)
}

pub fn find_console(resource_dir: Option<&Path>) -> PathBuf {
    let bundled = resource_dir.map(|r| r.join(CONSOLE_RESOURCE));
    if cfg!(debug_assertions) && !bundled.as_deref().is_some_and(Path::is_dir) {
        return Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../console/dist");
    }
    bundled.unwrap_or_else(|| PathBuf::from(CONSOLE_RESOURCE))
}

/// The engine's data root: `$VEYLTRACE_DATA` when the user set it, else an existing
/// `~/veyltrace-data` (shared with a checkout's CLI), else `<app data>/veyltrace-data`.
pub fn data_root(env_value: Option<OsString>, home_dir: Option<&Path>, app_home: &Path) -> PathBuf {
    if let Some(value) = env_value.filter(|v| !v.is_empty()) {
        return PathBuf::from(value);
    }
    if let Some(existing) = home_dir.map(|h| h.join(DATA_DIRNAME)).filter(|p| p.is_dir()) {
        return existing;
    }
    app_home.join(DATA_DIRNAME)
}

/// Make `<app_home>/config` a byte-identical copy of `bundled`, unless it already holds the copy
/// made for this `stamp` (app version and engine build). A config from an older build is moved
/// to its own backup folder, `config.previous-<old version>-<old commit>` (see `backup_name`),
/// which no later upgrade overwrites, so edits a user made are never lost silently.
pub fn sync_config(bundled: &Path, app_home: &Path, stamp: &str) -> io::Result<PathBuf> {
    let dest = app_home.join("config");
    let stamp_file = app_home.join("config.stamp");
    if dest.is_dir() && fs::read_to_string(&stamp_file).is_ok_and(|s| s == stamp) {
        return Ok(dest);
    }
    if !bundled.join("core.yaml").is_file() {
        return Err(io::Error::new(
            io::ErrorKind::NotFound,
            format!("{} has no core.yaml", bundled.display()),
        ));
    }
    fs::create_dir_all(app_home)?;
    let staging = app_home.join("config.new");
    remove_dir_if_present(&staging)?;
    copy_tree(bundled, &staging)?;
    if dest.exists() {
        let base = backup_name(&fs::read_to_string(&stamp_file).unwrap_or_default());
        let mut previous = app_home.join(&base);
        let mut n = 1;
        while previous.exists() {
            n += 1;
            previous = app_home.join(format!("{base}.{n}"));
        }
        fs::rename(&dest, &previous)?;
    }
    fs::rename(&staging, &dest)?;
    fs::write(&stamp_file, stamp)?;
    Ok(dest)
}

/// Backup folder name for a config copied under `stamp` ("<version> <commit>"): the version and
/// the first 12 characters of the commit, keeping only `[A-Za-z0-9.]`, so the name is valid on
/// every file system. An empty stamp gives `config.previous-unknown`.
fn backup_name(stamp: &str) -> String {
    const COMMIT_CHARS: usize = 12;
    let clean =
        |part: &str| -> String { part.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '.').collect() };
    let mut parts = stamp.split_whitespace();
    let version = parts.next().map(clean).unwrap_or_default();
    let commit: String = parts.next().map(clean).unwrap_or_default().chars().take(COMMIT_CHARS).collect();
    let label: Vec<String> = [version, commit].into_iter().filter(|p| !p.is_empty()).collect();
    if label.is_empty() {
        "config.previous-unknown".to_owned()
    } else {
        format!("config.previous-{}", label.join("-"))
    }
}

fn remove_dir_if_present(dir: &Path) -> io::Result<()> {
    match fs::remove_dir_all(dir) {
        Err(err) if err.kind() != io::ErrorKind::NotFound => Err(err),
        _ => Ok(()),
    }
}

fn copy_tree(from: &Path, to: &Path) -> io::Result<()> {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let target = to.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_tree(&entry.path(), &target)?;
        } else {
            fs::copy(entry.path(), &target)?;
        }
    }
    Ok(())
}

/// Shell preferences kept between launches.
#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
pub struct ShellSettings {
    /// The last engine port. Reused when free, so the console keeps its origin and with it its
    /// localStorage (theme, saved views) from one launch to the next.
    #[serde(default)]
    pub port: Option<u16>,
    /// Listen on the local network (`--allow-lan --lan-port`) so a paired phone can connect.
    #[serde(default)]
    pub lan: bool,
    /// The HTTPS port phones use while `lan` is on. Kept once chosen: a paired phone saved it.
    #[serde(default)]
    pub lan_port: Option<u16>,
    /// Check for updates when the app starts (#685). Off by default: no network call without the
    /// person's consent (NFR-6). Turned on in the Updates window; builds that cannot update
    /// themselves ignore it.
    #[serde(default)]
    pub auto_check: bool,
}

impl ShellSettings {
    pub fn load(path: &Path) -> ShellSettings {
        fs::read(path).ok().and_then(|bytes| serde_json::from_slice(&bytes).ok()).unwrap_or_default()
    }

    pub fn save(&self, path: &Path) -> io::Result<()> {
        let mut json = serde_json::to_vec_pretty(self).map_err(io::Error::other)?;
        json.push(b'\n');
        fs::write(path, json)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("vt-app-test-{}-{name}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn write(path: &Path, bytes: &[u8]) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, bytes).unwrap();
    }

    #[test]
    fn data_root_prefers_env_then_existing_home_then_app_data() {
        let dir = scratch("data-root");
        let app = dir.join("app");
        let home = dir.join("home");
        assert_eq!(data_root(Some("X:/data".into()), Some(&home), &app), PathBuf::from("X:/data"));
        assert_eq!(data_root(Some("".into()), Some(&home), &app), app.join("veyltrace-data"));
        fs::create_dir_all(home.join("veyltrace-data")).unwrap();
        assert_eq!(data_root(None, Some(&home), &app), home.join("veyltrace-data"));
        assert_eq!(data_root(None, None, &app), app.join("veyltrace-data"));
    }

    #[test]
    fn config_copy_is_byte_identical_and_reused_for_the_same_stamp() {
        let dir = scratch("config");
        let bundled = dir.join("bundled");
        write(&bundled.join("core.yaml"), b"a: 1\r\nkept: crlf\n");
        write(&bundled.join("calibration").join("re2.json"), b"{\"t\": 0.5}");
        let home = dir.join("home");

        let dest = sync_config(&bundled, &home, "1.0.0 abc").unwrap();
        assert_eq!(fs::read(dest.join("core.yaml")).unwrap(), b"a: 1\r\nkept: crlf\n");
        assert_eq!(fs::read(dest.join("calibration/re2.json")).unwrap(), b"{\"t\": 0.5}");

        // Same stamp: a user's edit survives.
        fs::write(dest.join("core.yaml"), b"edited").unwrap();
        sync_config(&bundled, &home, "1.0.0 abc").unwrap();
        assert_eq!(fs::read(dest.join("core.yaml")).unwrap(), b"edited");

        // New build: fresh copy, the edited one kept under the old build's name.
        sync_config(&bundled, &home, "1.0.1 def").unwrap();
        assert_eq!(fs::read(dest.join("core.yaml")).unwrap(), b"a: 1\r\nkept: crlf\n");
        assert_eq!(fs::read(home.join("config.previous-1.0.0-abc/core.yaml")).unwrap(), b"edited");
        assert!(!home.join("config.new").exists());

        // A second upgrade keeps the first backup: edits from two versions back survive.
        fs::write(dest.join("core.yaml"), b"edited again").unwrap();
        sync_config(&bundled, &home, "1.0.2 0123456789abcdef").unwrap();
        assert_eq!(fs::read(home.join("config.previous-1.0.0-abc/core.yaml")).unwrap(), b"edited");
        assert_eq!(fs::read(home.join("config.previous-1.0.1-def/core.yaml")).unwrap(), b"edited again");

        // The same old stamp again (reinstalling an older build) never overwrites a backup.
        fs::write(home.join("config.stamp"), "1.0.0 abc").unwrap();
        sync_config(&bundled, &home, "1.0.3 x").unwrap();
        assert!(home.join("config.previous-1.0.0-abc.2/core.yaml").is_file());
    }

    #[test]
    fn backup_names_are_portable() {
        assert_eq!(backup_name("1.0.0 0123456789abcdef0123\n"), "config.previous-1.0.0-0123456789ab");
        assert_eq!(backup_name("1.0.0 unknown+dirty"), "config.previous-1.0.0-unknowndirty");
        assert_eq!(backup_name("1.0.0"), "config.previous-1.0.0");
        assert_eq!(backup_name("1/0\\0 a:b"), "config.previous-100-ab");
        assert_eq!(backup_name(""), "config.previous-unknown");
    }

    #[test]
    fn config_copy_refuses_a_folder_without_core_yaml() {
        let dir = scratch("no-core");
        fs::create_dir_all(dir.join("bundled")).unwrap();
        let err = sync_config(&dir.join("bundled"), &dir.join("home"), "s").unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::NotFound);
        assert!(!dir.join("home").join("config").exists());
    }

    #[test]
    fn settings_round_trip_and_tolerate_garbage() {
        let dir = scratch("settings");
        let file = dir.join("shell.json");
        assert_eq!(ShellSettings::load(&file), ShellSettings::default());
        let settings =
            ShellSettings { port: Some(51234), lan: true, lan_port: Some(52345), auto_check: true };
        settings.save(&file).unwrap();
        assert_eq!(ShellSettings::load(&file), settings);
        // A file from 1.0 has no auto_check: the check at start stays off.
        fs::write(&file, br#"{"port": 51234, "lan": false, "lan_port": null}"#).unwrap();
        assert!(!ShellSettings::load(&file).auto_check);
        fs::write(&file, b"{not json").unwrap();
        assert_eq!(ShellSettings::load(&file), ShellSettings::default());
    }

    #[test]
    fn build_info_reads_the_stamp_and_labels_a_missing_one() {
        let dir = scratch("build");
        let file = dir.join("BUILD.json");
        assert_eq!(BuildInfo::read(&file).commit_label(), "unknown");
        fs::write(&file, br#"{"code_commit": "0123abc", "python": {"version": "3.12.13"}, "x": 1}"#).unwrap();
        let info = BuildInfo::read(&file);
        assert_eq!(info.commit_label(), "0123abc");
        assert_eq!(info.python.version, "3.12.13");
    }

    #[test]
    fn verbatim_drive_paths_lose_their_prefix() {
        assert_eq!(plain_path(PathBuf::from(r"\\?\C:\Apps\Veyltrace")), PathBuf::from(r"C:\Apps\Veyltrace"));
        assert_eq!(plain_path(PathBuf::from(r"C:\Apps")), PathBuf::from(r"C:\Apps"));
        let unc = PathBuf::from(r"\\?\UNC\server\share");
        assert_eq!(plain_path(unc.clone()), unc);
        let long = PathBuf::from(format!(r"\\?\C:\{}", "a".repeat(300)));
        assert_eq!(plain_path(long.clone()), long);
    }

    #[test]
    fn runtime_override_wins_and_python_path_matches_the_platform() {
        let runtime = find_runtime(Some("R".into()), Some(Path::new("res")));
        assert_eq!(runtime.root, PathBuf::from("R"));
        let python = runtime.python();
        if cfg!(windows) {
            assert!(python.ends_with("python/python.exe"));
        } else {
            assert!(python.ends_with("python/bin/python3"));
        }
    }
}
