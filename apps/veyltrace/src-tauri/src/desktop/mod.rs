//! Desktop shell: start the bundled engine, show the console it serves, stop it on exit.
//!
//! Windows: `splash` while the engine starts, `main` (the console at the engine's origin),
//! `error-<n>` when the engine does not start or stops, `pair-<n>` for phone pairing, `updates`
//! for the Updates window. Only `main` has its size and position remembered. The app exits when
//! its last window closes, and the engine with it.

mod engine;
mod http;
mod layout;
mod pages;
mod updates;

use std::fs;
use std::io::Write as _;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::menu::{
    AboutMetadata, CheckMenuItem, CheckMenuItemBuilder, Menu, MenuBuilder, MenuItemBuilder,
    PredefinedMenuItem, SubmenuBuilder,
};
use tauri::webview::{DownloadEvent, NewWindowResponse, PageLoadEvent};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Wry};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_window_state::{AppHandleExt as _, StateFlags};

use engine::{Engine, EngineEnv};
use layout::{BuildInfo, Layout, ShellSettings};
use pages::{Action, ConsoleAction, ConsoleRequest, MainNavigation, PageTheme};
use updates::{UpdateState, UpdateView};

const APP_VERSION: &str = env!("CARGO_PKG_VERSION");
const HEALTH_PATH: &str = "/api/v1/health";
/// How long the first start may take before the shell gives up (a priori: a cold first launch
/// imports pyarrow, duckdb and numpy while antivirus scans thousands of fresh files).
const STARTUP_TIMEOUT: Duration = Duration::from_secs(180);
/// Health poll interval and per-request timeout (a priori).
const POLL_EVERY: Duration = Duration::from_millis(250);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(2);
/// How often a running engine is checked for an unexpected exit (a priori).
const WATCH_EVERY: Duration = Duration::from_secs(1);
/// Lines of the engine log the error window shows.
const LOG_TAIL_LINES: usize = 120;

/// The main window's smallest size (audit W-08): the console reflows down to phone widths, but
/// below this the menus and a run page's sections stop being usable (a priori).
const MAIN_MIN_SIZE: (f64, f64) = (720.0, 480.0);
/// How long a replaced main window may take to go away before the new one is built (a priori:
/// it is a message to the event loop, normally done within a frame).
const WINDOW_GONE_TIMEOUT: Duration = Duration::from_secs(2);
/// Window state the plugin keeps for `main` (everything but visibility: the shell decides that).
fn kept_window_state() -> StateFlags {
    StateFlags::all() - StateFlags::VISIBLE
}

const SPLASH: &str = "splash";
const MAIN: &str = "main";
const ERROR_PREFIX: &str = "error-";
const PAIR_PREFIX: &str = "pair-";
const UPDATES: &str = "updates";

/// Shell state shared by the event loop, the boot thread and the watcher.
#[derive(Default)]
pub struct Shell {
    inner: Mutex<Inner>,
    booting: AtomicBool,
    /// An update is being installed: no engine may start until it fails (#685 review).
    installing: AtomicBool,
    /// A restart was asked for while a start was running.
    reboot: AtomicBool,
    /// Bumped on every engine start; a watcher for an older engine stops watching.
    generation: AtomicU64,
    /// The port the console is served on, for the main window's navigation policy.
    port: AtomicU16,
    /// Window label counter for error and pairing windows.
    windows: AtomicU64,
}

#[derive(Default)]
struct Inner {
    layout: Option<Layout>,
    build: BuildInfo,
    settings: ShellSettings,
    engine: Option<Engine>,
    exiting: bool,
    lan_item: Option<CheckMenuItem<Wry>>,
    /// Open the console's pairing panel once the engine is back (Pair a phone… turned the network
    /// on, which restarts the engine).
    pair_after_boot: bool,
    /// The bridge script the main window was built with (`window.__VEYLTRACE_SHELL__`).
    bridge_built: Option<String>,
    /// The Updates window's state.
    update: UpdateState,
    /// The update the last check found, until it is installed.
    #[cfg(veyltrace_updates)]
    pending: Option<tauri_plugin_updater::Update>,
}

impl Shell {
    fn lock(&self) -> MutexGuard<'_, Inner> {
        // A panic while holding the lock aborts the process (panic = "abort"), so a poisoned
        // lock only happens in tests; the data is still usable.
        self.inner.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    fn next_label(&self, prefix: &str) -> String {
        format!("{prefix}{}", self.windows.fetch_add(1, Ordering::Relaxed))
    }
}

/// Why the engine is not running.
enum Failure {
    Setup(String),
    MissingRuntime(std::path::PathBuf),
    Prepare(String, std::io::Error),
    Spawn(std::path::PathBuf, std::io::Error),
    /// Network mode needs the HTTPS port phones were paired with, and something else holds it.
    PortBusy(u16),
    Exited(Option<i32>),
    Crashed(Option<i32>),
    Timeout,
    Window(tauri::Error),
}

impl Failure {
    fn title(&self) -> &'static str {
        match self {
            Failure::Setup(_) | Failure::Prepare(..) => "Veyltrace could not prepare its folders",
            Failure::MissingRuntime(_) => "The engine is missing from this install",
            Failure::Spawn(..) => "The engine could not be started",
            Failure::PortBusy(_) => "The paired port is in use",
            Failure::Exited(_) => "The engine stopped while starting",
            Failure::Crashed(_) => "The engine stopped",
            Failure::Timeout => "The engine did not answer",
            Failure::Window(_) => "Veyltrace could not open its window",
        }
    }

    fn message(&self) -> String {
        match self {
            Failure::Setup(why) => why.clone(),
            Failure::Prepare(what, err) => format!("{what}: {err}"),
            Failure::MissingRuntime(dir) => format!(
                "No Python runtime in {}. Reinstall Veyltrace. In a development build, run `pnpm build-runtime` in apps/veyltrace first.",
                dir.display()
            ),
            Failure::Spawn(program, err) => format!("{}: {err}", program.display()),
            Failure::PortBusy(port) => format!(
                "The engine listens on the local network, and paired phones use HTTPS port {port}. Another program is using that port now. Close it and try again, or turn off Engine > Listen on the local network."
            ),
            Failure::Exited(Some(4)) => {
                "It refused its configuration (exit code 4). The log below names the setting.".to_owned()
            }
            Failure::Exited(Some(code)) => format!("It exited with code {code}. The log below says why."),
            Failure::Exited(None) => "It was stopped before it answered.".to_owned(),
            Failure::Crashed(code) => format!(
                "It exited{} while the app was open. A run in progress was interrupted. Try again to restart it.",
                code.map(|c| format!(" with code {c}")).unwrap_or_default()
            ),
            Failure::Timeout => format!(
                "No answer from {HEALTH_PATH} after {} s. The log below shows how far it got.",
                STARTUP_TIMEOUT.as_secs()
            ),
            Failure::Window(err) => err.to_string(),
        }
    }
}

/// Give the updater plugin its configuration from `tauri.updater.conf.json`, compiled in, so a
/// signed build has the key and endpoint whichever config files it was built with. Builds without
/// updates leave the configuration alone.
pub fn prepare_context(context: &mut tauri::Context<Wry>) {
    if updates::ENABLED {
        context.config_mut().plugins.0.insert("updater".to_owned(), updates::plugin_config());
    }
}

/// Register the desktop plugins, state, setup and menu handling.
pub fn configure(builder: tauri::Builder<Wry>) -> tauri::Builder<Wry> {
    let builder = builder
        // First, so a second launch exits before it starts anything.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| focus_front(app)))
        .plugin(
            tauri_plugin_window_state::Builder::new()
                .with_filter(|label| label == MAIN)
                .with_state_flags(kept_window_state())
                .build(),
        );
    // Registered only in a build that can update itself; it grants web content nothing (the app
    // has no capability that names it), so only this Rust code drives it.
    #[cfg(veyltrace_updates)]
    let builder = builder.plugin(tauri_plugin_updater::Builder::new().build());
    builder
        .manage(Shell::default())
        .setup(|app| {
            setup(app.handle());
            Ok(())
        })
        // Menu actions may open windows, which must not happen inside an event-loop callback.
        .on_menu_event(|app, event| {
            let (app, id) = (app.clone(), event.id().as_ref().to_owned());
            thread::spawn(move || on_menu(&app, &id));
        })
}

/// Stop the engine when the app exits.
pub fn on_run_event(app: &AppHandle, event: &RunEvent) {
    if let RunEvent::Exit = event {
        let shell = app.state::<Shell>();
        let engine = {
            let mut inner = shell.lock();
            inner.exiting = true;
            inner.engine.take()
        };
        drop(engine);
    }
}

fn setup(app: &AppHandle) {
    match resolve_layout(app) {
        Ok(layout) => {
            let shell = app.state::<Shell>();
            let mut inner = shell.lock();
            inner.build = layout.runtime.build_info();
            inner.settings = ShellSettings::load(&layout.settings_file());
            inner.layout = Some(layout);
        }
        Err(why) => {
            show_error(app, &Failure::Setup(why));
            return;
        }
    }
    #[cfg(target_os = "macos")]
    match build_menu(app) {
        Ok(menu) => {
            let _ = app.set_menu(menu);
        }
        Err(err) => log(app, &format!("menu: {err}")),
    }
    boot(app);
    // The one network call the person may allow at start (NFR-6): off unless they turned it on in
    // the Updates window. It does not wait for the engine.
    #[cfg(veyltrace_updates)]
    if app.state::<Shell>().lock().settings.auto_check {
        let app = app.clone();
        thread::spawn(move || updates::check(&app, false));
    }
}

fn resolve_layout(app: &AppHandle) -> Result<Layout, String> {
    let paths = app.path();
    let home = paths.app_local_data_dir().map_err(|e| format!("no app data folder: {e}"))?;
    fs::create_dir_all(&home).map_err(|e| format!("{}: {e}", home.display()))?;
    let resources = paths.resource_dir().ok().map(layout::plain_path);
    let data = layout::data_root(std::env::var_os(layout::DATA_ENV), paths.home_dir().ok().as_deref(), &home);
    Ok(Layout {
        runtime: layout::find_runtime(std::env::var_os(layout::RUNTIME_ENV), resources.as_deref()),
        console: layout::find_console(resources.as_deref()),
        home,
        data,
    })
}

/// Start (or restart) the engine behind the splash window, then show the console or the error.
fn boot(app: &AppHandle) {
    let shell = app.state::<Shell>();
    if shell.installing.load(Ordering::SeqCst) {
        return; // the update installer owns the app's files now
    }
    if shell.booting.swap(true, Ordering::SeqCst) {
        // A start is under way with the old settings: start once more when it is done.
        shell.reboot.store(true, Ordering::SeqCst);
        return;
    }
    if let Err(err) = open_splash(app) {
        log(app, &format!("splash: {err}"));
    }
    close_windows(app, ERROR_PREFIX);
    if let Some(main) = app.get_webview_window(MAIN) {
        let _ = main.hide();
    }
    let app = app.clone();
    // This thread ends once the console shows. The engine does not end with it: `Engine::spawn`
    // starts every child on the spawner thread, which lives as long as the app (engine.rs).
    thread::spawn(move || {
        match start_engine(&app) {
            Ok((port, generation)) => match show_main(&app, port) {
                Ok(()) => watch(app.clone(), generation),
                Err(err) => show_error(&app, &Failure::Window(err)),
            },
            Err(failure) => show_error(&app, &failure),
        }
        if let Some(splash) = app.get_webview_window(SPLASH) {
            let _ = splash.destroy();
        }
        let shell = app.state::<Shell>();
        shell.booting.store(false, Ordering::SeqCst);
        if shell.reboot.swap(false, Ordering::SeqCst) {
            boot(&app);
        }
    });
}

fn start_engine(app: &AppHandle) -> Result<(u16, u64), Failure> {
    let shell = app.state::<Shell>();
    let previous = shell.lock().engine.take();
    drop(previous); // stops it, outside the lock
    let (layout, build, mut settings) = {
        let inner = shell.lock();
        (inner.layout.clone(), inner.build.clone(), inner.settings.clone())
    };
    let layout = layout.ok_or_else(|| Failure::Setup("the app folders were not resolved".to_owned()))?;

    splash_status(app, "Preparing the configuration", "");
    let python = layout.runtime.python();
    if !python.is_file() {
        return Err(Failure::MissingRuntime(layout.runtime.root.clone()));
    }
    let stamp = format!("{APP_VERSION} {}\n", build.code_commit);
    let config_dir = layout::sync_config(&layout.runtime.config(), &layout.home, &stamp)
        .map_err(|e| Failure::Prepare("copying the engine configuration".to_owned(), e))?;
    fs::create_dir_all(&layout.data)
        .map_err(|e| Failure::Prepare(format!("creating the data folder {}", layout.data.display()), e))?;
    let port = engine::choose_port(settings.port, false)
        .map_err(|e| Failure::Prepare("finding a free port".to_owned(), e))?;
    // The phones' HTTPS listener (#685): its port is kept once chosen, because paired phones saved
    // it; a busy one is an error to explain, never a silent move.
    let lan_port = if settings.lan {
        let chosen = engine::choose_port(settings.lan_port, true).map_err(|e| {
            match (settings.lan_port, e.kind()) {
                (Some(p), std::io::ErrorKind::AddrInUse | std::io::ErrorKind::PermissionDenied) => {
                    Failure::PortBusy(p)
                }
                _ => Failure::Prepare("finding a free network port".to_owned(), e),
            }
        })?;
        Some(chosen)
    } else {
        None
    };
    if settings.port != Some(port) || (lan_port.is_some() && settings.lan_port != lan_port) {
        settings.port = Some(port);
        settings.lan_port = lan_port.or(settings.lan_port);
        // Save what the shell holds now, ports included: another setting (the check at start) may
        // have changed since this start began.
        let saved = {
            let mut inner = shell.lock();
            inner.settings.port = settings.port;
            inner.settings.lan_port = settings.lan_port;
            inner.settings.save(&layout.settings_file())
        };
        if let Err(err) = saved {
            log(app, &format!("cannot save {}: {err}", layout.settings_file().display()));
        }
    }
    let log_file = engine::rotate_log(&layout.logs(), "engine")
        .map_err(|e| Failure::Prepare(format!("opening the log in {}", layout.logs().display()), e))?;

    let env = EngineEnv {
        python: python.clone(),
        config_dir,
        data_root: layout.data.clone(),
        console_dist: layout.console.clone(),
        code_commit: build.code_commit.clone(),
        cwd: layout.home.clone(),
    };
    let spec = env.gateway(port, lan_port);
    log(app, &format!("start {} {:?} (data {})", spec.program.display(), spec.args, layout.data.display()));
    splash_status(app, "Starting the engine", "");
    let engine = Engine::spawn(&spec, &log_file).map_err(|e| Failure::Spawn(python, e))?;
    let generation = shell.generation.fetch_add(1, Ordering::SeqCst) + 1;
    {
        let mut inner = shell.lock();
        if inner.exiting {
            return Err(Failure::Exited(None)); // dropping `engine` stops it
        }
        inner.engine = Some(engine);
    }
    splash_status(
        app,
        "Waiting for the engine",
        "Loading the analysis libraries. The first launch can take up to a minute.",
    );
    wait_ready(&shell, port)?;
    shell.port.store(port, Ordering::SeqCst);
    log(app, &format!("engine ready on 127.0.0.1:{port}"));
    Ok((port, generation))
}

/// Poll `/api/v1/health` until it answers, the process exits, or the timeout passes.
fn wait_ready(shell: &Shell, port: u16) -> Result<(), Failure> {
    let started = Instant::now();
    loop {
        {
            let mut inner = shell.lock();
            let Some(engine) = inner.engine.as_mut() else {
                return Err(Failure::Exited(None));
            };
            if let Some(status) = engine.exited() {
                inner.engine = None;
                return Err(Failure::Exited(status.code()));
            }
        }
        if let Ok(response) = http::get(port, HEALTH_PATH, REQUEST_TIMEOUT) {
            if response.status == 200 && http::is_health_body(&response.body) {
                return Ok(());
            }
        }
        if started.elapsed() > STARTUP_TIMEOUT {
            let engine = shell.lock().engine.take();
            drop(engine);
            return Err(Failure::Timeout);
        }
        thread::sleep(POLL_EVERY);
    }
}

/// Report an engine that exits while the app is open.
fn watch(app: AppHandle, generation: u64) {
    thread::spawn(move || loop {
        thread::sleep(WATCH_EVERY);
        let shell = app.state::<Shell>();
        let code = {
            let mut inner = shell.lock();
            if inner.exiting || shell.generation.load(Ordering::SeqCst) != generation {
                return;
            }
            let Some(engine) = inner.engine.as_mut() else {
                return;
            };
            let Some(status) = engine.exited() else {
                continue;
            };
            inner.engine = None;
            status.code()
        };
        log(&app, &format!("engine exited unexpectedly: {code:?}"));
        show_error(&app, &Failure::Crashed(code));
        return;
    });
}

fn open_splash(app: &AppHandle) -> tauri::Result<()> {
    if let Some(splash) = app.get_webview_window(SPLASH) {
        return splash.show();
    }
    WebviewWindowBuilder::new(app, SPLASH, WebviewUrl::App("splash.html".into()))
        .title("Veyltrace")
        .inner_size(440.0, 260.0)
        .resizable(false)
        .maximizable(false)
        .decorations(false)
        .center()
        .on_navigation(pages::is_shell_asset)
        .build()
        .map(|_| ())
}

fn splash_status(app: &AppHandle, step: &str, detail: &str) {
    if let Some(splash) = app.get_webview_window(SPLASH) {
        let _ = splash.eval(pages::status_script(step, detail));
    }
}

fn show_main(app: &AppHandle, port: u16) -> tauri::Result<()> {
    let pair = std::mem::take(&mut app.state::<Shell>().lock().pair_after_boot);
    let route = if pair { pages::PAIR_ROUTE } else { "/" };
    let url =
        Url::parse(&format!("http://127.0.0.1:{port}{route}")).map_err(|e| tauri::Error::Anyhow(e.into()))?;
    let bridge = pages::bridge_script(&shell_bridge(app));
    if let Some(main) = app.get_webview_window(MAIN) {
        if app.state::<Shell>().lock().bridge_built.as_deref() == Some(bridge.as_str()) {
            main.navigate(url)?;
            main.show()?;
            return main.set_focus();
        }
        // What the console is told changed (the network listener, the check at start), and an
        // initialization script is fixed when its window is built: build the window again. It was
        // hidden while the engine restarted, so nobody sees it go; its size and place are kept.
        let _ = app.save_window_state(kept_window_state());
        main.destroy()?;
        let since = Instant::now();
        while app.get_webview_window(MAIN).is_some() && since.elapsed() < WINDOW_GONE_TIMEOUT {
            thread::sleep(Duration::from_millis(10));
        }
    }
    let on_nav = app.clone();
    let on_new = app.clone();
    let on_load = app.clone();
    let builder = WebviewWindowBuilder::new(app, MAIN, WebviewUrl::External(url))
        .title("Veyltrace")
        .inner_size(1280.0, 820.0)
        .min_inner_size(MAIN_MIN_SIZE.0, MAIN_MIN_SIZE.1)
        .center()
        // The console's view of the shell (console/src/shell.ts), set before its scripts run.
        .initialization_script(&bridge)
        // The console's Import page takes files by drag and drop; WebView2 delivers HTML5 drop
        // events only without Tauri's own handler (the shell reads no DragDropEvent). A file dropped
        // elsewhere navigates to a file: URL, which on_navigation refuses and never opens (#685).
        .disable_drag_drop_handler()
        .on_navigation(move |url| {
            let port = on_nav.state::<Shell>().port.load(Ordering::SeqCst);
            match pages::main_navigation(url, port) {
                MainNavigation::Allow => true,
                MainNavigation::Shell(request) => {
                    // Off the navigation callback, as for the shell pages: an action may open a
                    // window, which deadlocks WebView2 inside it.
                    let app = on_nav.clone();
                    thread::spawn(move || run_console_action(&app, request));
                    false
                }
                MainNavigation::Ignore => false,
                MainNavigation::External => {
                    open_external(&on_nav, url);
                    false
                }
            }
        })
        .on_new_window(move |url, _features| {
            open_external(&on_new, &url);
            NewWindowResponse::Deny
        })
        // A setting that changed while this page was open: give the loaded page the current facts.
        .on_page_load(move |window, payload| {
            if payload.event() == PageLoadEvent::Finished {
                let _ = window.eval(pages::bridge_refresh_script(&shell_bridge(&on_load)));
            }
        })
        // A download (a run's card, a report) lands in the Downloads folder with no sign in the
        // console; show it in the file manager once it is there (audit W-12).
        .on_download(move |webview, event| {
            if let DownloadEvent::Finished { path: Some(path), success: true, .. } = event {
                if let Err(err) = webview.app_handle().opener().reveal_item_in_dir(&path) {
                    log(webview.app_handle(), &format!("cannot show {}: {err}", path.display()));
                }
            }
            true
        });
    #[cfg(not(target_os = "macos"))]
    let builder = builder.menu(build_menu(app)?);
    let main = builder.build()?;
    app.state::<Shell>().lock().bridge_built = Some(bridge);
    main.set_focus()
}

/// What the console is told about the shell (`window.__VEYLTRACE_SHELL__`).
fn shell_bridge(app: &AppHandle) -> pages::ShellBridge {
    let shell = app.state::<Shell>();
    let inner = shell.lock();
    let dir = |pick: fn(&Layout) -> std::path::PathBuf| {
        inner.layout.as_ref().map(|l| pick(l).display().to_string()).unwrap_or_default()
    };
    pages::ShellBridge {
        version: APP_VERSION.to_owned(),
        updates: updates::bridge_word(),
        auto_check: updates::ENABLED && inner.settings.auto_check,
        data_dir: dir(|l| l.data.clone()),
        config_dir: dir(Layout::config),
        logs_dir: dir(Layout::logs),
        lan: inner.settings.lan,
    }
}

/// Tell an open console that a setting changed.
fn refresh_bridge(app: &AppHandle) {
    if let Some(main) = app.get_webview_window(MAIN) {
        let _ = main.eval(pages::bridge_refresh_script(&shell_bridge(app)));
    }
}

/// A request from the console (console/src/shell.ts `shellAction`).
fn run_console_action(app: &AppHandle, request: ConsoleRequest) {
    match request.action {
        ConsoleAction::Updates => open_updates(app, request.theme),
        ConsoleAction::LanOnPair => run_action(app, MAIN, Action::LanOnPair),
        ConsoleAction::OpenData => open_folder(app, |l| l.data.clone()),
        ConsoleAction::OpenConfig => open_folder(app, Layout::config),
        ConsoleAction::OpenLogs => open_folder(app, Layout::logs),
        ConsoleAction::RestartEngine => boot(app),
    }
}

fn show_error(app: &AppHandle, failure: &Failure) {
    let shell = app.state::<Shell>();
    if shell.lock().exiting {
        return; // the app is closing: no new windows
    }
    let logs = shell.lock().layout.as_ref().map(Layout::logs);
    let log_path = logs.map(|dir| dir.join("engine.log"));
    let page = pages::ErrorPage {
        title: failure.title().to_owned(),
        message: failure.message(),
        log_path: log_path.as_ref().map(|p| p.display().to_string()).unwrap_or_default(),
        log_tail: log_path.as_ref().map(|p| engine::log_tail(p, LOG_TAIL_LINES)).unwrap_or_default(),
        app_version: APP_VERSION.to_owned(),
        commit: shell.lock().build.commit_label().to_owned(),
    };
    log(app, &format!("{}: {}", page.title, page.message));
    close_windows(app, ERROR_PREFIX);
    let label = shell.next_label(ERROR_PREFIX);
    let built = WebviewWindowBuilder::new(app, &label, WebviewUrl::App("error.html".into()))
        .title("Veyltrace")
        .inner_size(780.0, 640.0)
        .min_inner_size(520.0, 420.0)
        .center()
        .initialization_script(pages::data_script(&page))
        .on_navigation(shell_navigation(app, &label))
        .build();
    match built {
        // With the console gone, closing this window quits the app.
        Ok(_) => {
            if let Some(main) = app.get_webview_window(MAIN) {
                let _ = main.destroy();
            }
            close_windows(app, PAIR_PREFIX);
        }
        Err(err) => {
            log(app, &format!("cannot open the error window: {err}"));
            app.exit(1);
        }
    }
}

/// Navigation policy of the shell pages: their own assets, their action links, and external links
/// handed to the system browser.
fn shell_navigation(app: &AppHandle, label: &str) -> impl Fn(&Url) -> bool + Send + 'static {
    let app = app.clone();
    let label = label.to_owned();
    move |url: &Url| {
        if let Some(action) = pages::action_of(url) {
            // Off the webview's navigation callback: creating a window inside it (Try again opens
            // the splash) deadlocks WebView2 on Windows.
            let (app, label) = (app.clone(), label.clone());
            thread::spawn(move || run_action(&app, &label, action));
            return false;
        }
        if pages::is_shell_asset(url) {
            return true;
        }
        open_external(&app, url);
        false
    }
}

fn run_action(app: &AppHandle, label: &str, action: Action) {
    match action {
        Action::Retry => boot(app),
        Action::OpenLogs => open_folder(app, |l| l.logs()),
        Action::Quit => app.exit(0),
        Action::LanOn => set_lan(app, true),
        Action::LanOnPair => {
            close_windows(app, PAIR_PREFIX);
            let already = app.state::<Shell>().lock().settings.lan;
            if already {
                // The console may ask while the listener is already on: no restart needed.
                open_console_route(app, pages::PAIR_ROUTE);
            } else {
                app.state::<Shell>().lock().pair_after_boot = true;
                set_lan(app, true);
            }
        }
        Action::Close => {
            if let Some(window) = app.get_webview_window(label) {
                let _ = window.close();
            }
        }
        Action::CheckUpdates => {
            #[cfg(veyltrace_updates)]
            updates::check(app, true);
        }
        Action::InstallUpdate => {
            #[cfg(veyltrace_updates)]
            updates::install(app);
        }
        Action::AutoCheckOn => set_auto_check(app, true),
        Action::AutoCheckOff => set_auto_check(app, false),
    }
}

/// The Updates window (Help > Check for updates…, or the console's Settings): what this build can
/// do, the check-at-start switch, Check now, and an update found with its notes. It checks nothing
/// by opening.
fn open_updates(app: &AppHandle, theme: Option<PageTheme>) {
    if let Some(window) = app.get_webview_window(UPDATES) {
        push_update(app);
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }
    let mut builder = WebviewWindowBuilder::new(app, UPDATES, WebviewUrl::App("updates.html".into()))
        .title("Veyltrace updates")
        .inner_size(600.0, 560.0)
        .min_inner_size(440.0, 380.0)
        .center()
        .initialization_script(pages::data_script(&update_view(app)))
        .on_navigation(shell_navigation(app, UPDATES));
    // The console's theme when it named one (audit W-14), else the system's; the background
    // matches the page's, so the window does not flash white before a dark page paints.
    if let Some(theme) = theme {
        let (tauri_theme, background) = match theme {
            PageTheme::Light => (tauri::Theme::Light, tauri::window::Color(0xff, 0xff, 0xff, 0xff)),
            PageTheme::Dark => (tauri::Theme::Dark, tauri::window::Color(0x0e, 0x11, 0x10, 0xff)),
        };
        builder = builder.theme(Some(tauri_theme)).background_color(background);
    }
    if let Err(err) = builder.build() {
        log(app, &format!("cannot open the Updates window: {err}"));
    }
}

/// The Updates window's data.
fn update_view(app: &AppHandle) -> UpdateView {
    let shell = app.state::<Shell>();
    let inner = shell.lock();
    UpdateView {
        enabled: updates::ENABLED,
        version: APP_VERSION.to_owned(),
        commit: inner.build.commit_label().to_owned(),
        auto_check: updates::ENABLED && inner.settings.auto_check,
        platform: updates::platform(),
        state: inner.update.clone(),
    }
}

/// Repaint the Updates window, if it is open.
fn push_update(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(UPDATES) {
        let _ = window.eval(pages::update_script(&update_view(app)));
    }
}

/// Set the Updates window's state and repaint it.
#[cfg_attr(not(veyltrace_updates), allow(dead_code))]
fn set_update_state(app: &AppHandle, state: UpdateState) {
    app.state::<Shell>().lock().update = state;
    push_update(app);
}

/// The check-at-start switch: saved in shell.json, told to the console.
fn set_auto_check(app: &AppHandle, on: bool) {
    if !updates::ENABLED {
        return;
    }
    let shell = app.state::<Shell>();
    let saved = {
        let mut inner = shell.lock();
        inner.settings.auto_check = on;
        inner.layout.as_ref().map(|layout| inner.settings.save(&layout.settings_file()))
    };
    if let Some(Err(err)) = saved {
        log(app, &format!("cannot save the update setting: {err}"));
    }
    push_update(app);
    refresh_bridge(app);
}

fn set_lan(app: &AppHandle, lan: bool) {
    let shell = app.state::<Shell>();
    // Never call into a menu item while holding the lock: `set_checked` waits for the main thread,
    // and the main thread's page-load handler takes the lock for the console bridge (a deadlock
    // found in the #685 Phase 3 review).
    let item = shell.lock().lan_item.clone();
    if let Some(item) = item {
        let _ = item.set_checked(lan);
    }
    let saved = {
        let mut inner = shell.lock();
        if inner.settings.lan == lan {
            return;
        }
        inner.settings.lan = lan;
        inner.layout.as_ref().map(|layout| inner.settings.save(&layout.settings_file()))
    };
    if let Some(Err(err)) = saved {
        log(app, &format!("cannot save the network setting: {err}"));
    }
    boot(app);
}

/// "Pair a phone…" (#685): with the network listener on, open the console's Devices page with a
/// fresh one-time code and its QR code. Off, first ask on a shell page, because turning it on
/// restarts the engine (a run in progress stops).
fn show_pairing(app: &AppHandle) {
    let shell = app.state::<Shell>();
    let (lan, lan_port) = {
        let inner = shell.lock();
        (inner.settings.lan, inner.settings.lan_port)
    };
    if lan {
        open_console_route(app, pages::PAIR_ROUTE);
        return;
    }
    close_windows(app, PAIR_PREFIX);
    let label = shell.next_label(PAIR_PREFIX);
    let page = pages::PairPage { lan_port, windows: cfg!(windows) };
    let built = WebviewWindowBuilder::new(app, &label, WebviewUrl::App("pair.html".into()))
        .title("Pair a phone")
        .inner_size(560.0, 460.0)
        .min_inner_size(420.0, 360.0)
        .center()
        .initialization_script(pages::data_script(&page))
        .on_navigation(shell_navigation(app, &label))
        .build();
    if let Err(err) = built {
        log(app, &format!("cannot open the pairing window: {err}"));
    }
}

/// Show `route` of the console in the main window. Not while the engine (re)starts: the splash is
/// up, and the main window comes back on its own when the engine is ready.
fn open_console_route(app: &AppHandle, route: &str) {
    let shell = app.state::<Shell>();
    if shell.booting.load(Ordering::SeqCst) {
        return;
    }
    let port = shell.port.load(Ordering::SeqCst);
    let Some(main) = app.get_webview_window(MAIN) else { return };
    if let Ok(url) = Url::parse(&format!("http://127.0.0.1:{port}{route}")) {
        let _ = main.navigate(url);
        let _ = main.show();
        let _ = main.set_focus();
    }
}

fn build_menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let shell = app.state::<Shell>();
    let (lan, commit) = {
        let inner = shell.lock();
        (inner.settings.lan, inner.build.commit_label().to_owned())
    };
    let about = PredefinedMenuItem::about(
        app,
        Some("About Veyltrace"),
        Some(AboutMetadata {
            name: Some("Veyltrace".to_owned()),
            version: Some(APP_VERSION.to_owned()),
            comments: Some(format!("Root-cause analysis for microservice outages.\nEngine build: {commit}")),
            license: Some("Apache-2.0".to_owned()),
            icon: app.default_window_icon().cloned(),
            ..Default::default()
        }),
    )?;
    let lan_item =
        CheckMenuItemBuilder::with_id("lan", "Listen on the local network").checked(lan).build(app)?;
    shell.lock().lan_item = Some(lan_item.clone());

    let settings = MenuItemBuilder::with_id("settings", "Settings…").accelerator("CmdOrCtrl+,").build(app)?;
    let check_updates = MenuItemBuilder::with_id("updates", "Check for updates…").build(app)?;
    let file = SubmenuBuilder::new(app, "File")
        .item(&MenuItemBuilder::with_id("import", "Import telemetry…").build(app)?)
        .separator()
        .item(&MenuItemBuilder::with_id("open-data", "Open data folder").build(app)?)
        .item(&MenuItemBuilder::with_id("open-runs", "Open runs folder").build(app)?)
        .item(&MenuItemBuilder::with_id("open-config", "Open config folder").build(app)?)
        .item(&MenuItemBuilder::with_id("open-logs", "Open logs folder").build(app)?);
    // On macOS, Settings… sits in the app menu, where people look for it.
    #[cfg(not(target_os = "macos"))]
    let file = file.separator().item(&settings);
    let file = file
        .separator()
        .item(&MenuItemBuilder::with_id("quit", "Quit").accelerator("CmdOrCtrl+Q").build(app)?)
        .build()?;
    let engine_menu = SubmenuBuilder::new(app, "Engine")
        .item(&MenuItemBuilder::with_id("pair", "Pair a phone…").build(app)?)
        .item(&lan_item)
        .separator()
        .item(&MenuItemBuilder::with_id("restart", "Restart engine").build(app)?)
        .build()?;
    let view = SubmenuBuilder::new(app, "View")
        .item(&MenuItemBuilder::with_id("reload", "Reload").accelerator("CmdOrCtrl+R").build(app)?)
        .build()?;
    let help = SubmenuBuilder::new(app, "Help")
        .item(&MenuItemBuilder::with_id("help", "Veyltrace Help").build(app)?)
        .item(&MenuItemBuilder::with_id("shortcuts", "Keyboard shortcuts").build(app)?)
        .separator()
        .item(&check_updates);
    // On macOS, About sits in the app menu.
    #[cfg(not(target_os = "macos"))]
    let help = help.separator().item(&about);
    let help = help.build()?;

    let builder = MenuBuilder::new(app);
    #[cfg(target_os = "macos")]
    let builder = builder.item(
        &SubmenuBuilder::new(app, "Veyltrace")
            .item(&about)
            .separator()
            .item(&settings)
            .separator()
            .item(&PredefinedMenuItem::hide(app, None)?)
            .item(&PredefinedMenuItem::quit(app, None)?)
            .build()?,
    );
    builder.items(&[&file, &engine_menu, &view, &help]).build()
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        "import" => open_console_route(app, pages::IMPORT_ROUTE),
        "open-data" => open_folder(app, |l| l.data.clone()),
        "open-runs" => open_folder(app, Layout::runs),
        "open-config" => open_folder(app, Layout::config),
        "open-logs" => open_folder(app, Layout::logs),
        "settings" => open_console_route(app, pages::SETTINGS_ROUTE),
        "help" => open_console_route(app, pages::HELP_ROUTE),
        "shortcuts" => open_console_route(app, pages::SHORTCUTS_ROUTE),
        "updates" => open_updates(app, None),
        "quit" => app.exit(0),
        "pair" => show_pairing(app),
        // The network listener needs no token to start (#685): it serves HTTPS only and refuses
        // every request without a paired device's token.
        "lan" => {
            let lan = app.state::<Shell>().lock().settings.lan;
            set_lan(app, !lan);
        }
        "restart" => boot(app),
        "reload" => {
            if let Some(main) = app.get_webview_window(MAIN) {
                let _ = main.reload();
            }
        }
        _ => {}
    }
}

fn open_folder(app: &AppHandle, pick: impl Fn(&Layout) -> std::path::PathBuf) {
    let Some(dir) = app.state::<Shell>().lock().layout.as_ref().map(pick) else {
        return;
    };
    let _ = fs::create_dir_all(&dir);
    if let Err(err) = app.opener().open_path(dir.display().to_string(), None::<&str>) {
        log(app, &format!("cannot open {}: {err}", dir.display()));
    }
}

fn open_external(app: &AppHandle, url: &Url) {
    if pages::opens_externally(url) {
        if let Err(err) = app.opener().open_url(url.as_str(), None::<&str>) {
            log(app, &format!("cannot open {url}: {err}"));
        }
    }
}

fn focus_front(app: &AppHandle) {
    let windows = app.webview_windows();
    let front: Option<&WebviewWindow> = windows
        .get(MAIN)
        .filter(|w| w.is_visible().unwrap_or(false))
        .or_else(|| windows.values().find(|w| w.label().starts_with(ERROR_PREFIX)))
        .or_else(|| windows.get(SPLASH));
    if let Some(window) = front {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn close_windows(app: &AppHandle, prefix: &str) {
    for (label, window) in app.webview_windows() {
        if label.starts_with(prefix) {
            let _ = window.destroy();
        }
    }
}

/// Append one line to `<app data>/logs/shell.log` (the app may read the clock; analysis code
/// never does).
fn log(app: &AppHandle, line: &str) {
    let logs = app.state::<Shell>().lock().layout.as_ref().map(Layout::logs);
    let Some(dir) = logs else {
        return;
    };
    let _ = append_line(&dir, line);
}

fn append_line(dir: &Path, line: &str) -> std::io::Result<()> {
    fs::create_dir_all(dir)?;
    let secs = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let mut file = fs::File::options().create(true).append(true).open(dir.join("shell.log"))?;
    writeln!(file, "{secs} {line}")
}
