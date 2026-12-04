//! The engine child process: `python -I -m veyltrace_gateway` from the bundled runtime.
//!
//! The child never outlives the shell. On Windows it runs in a job object that kills it when the
//! shell's last handle closes, which also covers a shell crash. On Unix it leads its own process
//! group, which `stop` signals as a whole; on Linux the kernel also sends it SIGTERM when the
//! shell dies (the parent-death signal).
//!
//! Linux sends that signal when the *thread* that started the child exits, not when the process
//! does (prctl(2): the parent "is considered to be the thread that created this process"). The
//! shell starts engines from threads that end soon after (boot, Try again, the network toggle,
//! a new pairing), and v1.0.0 lost its engine about a second after it was ready. So every child
//! is started on one thread that lives as long as the app (`spawner`), whichever thread asks.

use std::ffi::OsString;
use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom};
use std::net::{Ipv4Addr, TcpListener};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

/// Thread pins the CLI sets before numpy loads (core cli.py). Without them a desktop run could sum
/// floats in a different order than the CLI and the benchmark did. VECLIB covers macOS Accelerate.
pub const THREAD_PINS: [&str; 4] =
    ["OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"];
/// Core reads the config directory from this variable (core config.py `CONFIG_DIR_ENV`).
pub const CONFIG_DIR_ENV: &str = "VEYLTRACE_CONFIG_DIR";
/// The engine build stamp for installs outside git (APP-04): what `code_commit()` returned in the
/// checkout the runtime was built from.
pub const CODE_COMMIT_ENV: &str = "VEYLTRACE_CODE_COMMIT";
/// The bind for "Listen on the local network": every IPv4 interface.
const LAN_HOST: &str = "0.0.0.0";

/// Everything the engine needs from the shell, for the gateway and for one-shot commands.
#[derive(Clone, Debug)]
pub struct EngineEnv {
    pub python: PathBuf,
    pub config_dir: PathBuf,
    pub data_root: PathBuf,
    pub console_dist: PathBuf,
    pub code_commit: String,
    pub cwd: PathBuf,
}

/// One child process to start: program, arguments, extra environment and working directory.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LaunchSpec {
    pub program: PathBuf,
    pub args: Vec<OsString>,
    pub env: Vec<(String, OsString)>,
    pub cwd: PathBuf,
}

impl EngineEnv {
    /// `python -I -X utf8 -B -m <module> <args>`. `-I` isolates the runtime from the user's
    /// PYTHONPATH, site-packages and current directory; `-X utf8` replaces PYTHONUTF8, which `-I`
    /// ignores; `-B` keeps the install folder unwritten (the build precompiled everything).
    fn python(&self, module: &str, args: &[&str]) -> LaunchSpec {
        let mut argv: Vec<OsString> =
            ["-I", "-X", "utf8", "-B", "-m", module].iter().map(OsString::from).collect();
        argv.extend(args.iter().map(OsString::from));
        let mut env: Vec<(String, OsString)> = vec![
            (CONFIG_DIR_ENV.to_owned(), self.config_dir.clone().into_os_string()),
            (super::layout::DATA_ENV.to_owned(), self.data_root.clone().into_os_string()),
        ];
        env.extend(THREAD_PINS.iter().map(|name| ((*name).to_owned(), OsString::from("1"))));
        if !self.code_commit.is_empty() {
            env.push((CODE_COMMIT_ENV.to_owned(), OsString::from(&self.code_commit)));
        }
        LaunchSpec { program: self.python.clone(), args: argv, env, cwd: self.cwd.clone() }
    }

    /// The gateway on `127.0.0.1:port`, serving the bundled console on the same origin; with
    /// `lan`, on every interface (`--allow-lan`; the gateway then requires its bearer token).
    pub fn gateway(&self, port: u16, lan: bool) -> LaunchSpec {
        let port = port.to_string();
        let console = self.console_dist.to_string_lossy();
        let mut args = vec!["--port", port.as_str(), "--console-dist", console.as_ref()];
        if lan {
            args.extend(["--host", LAN_HOST, "--allow-lan"]);
        }
        self.python("veyltrace_gateway", &args)
    }

    /// `python -m veyltrace_gateway pair --json` for the gateway on `port` in LAN mode: mints a
    /// new token (the old one stops working) and prints one JSON line with the URL a phone uses
    /// (this machine's LAN address), the token, and the QR payload.
    pub fn pair(&self, port: u16) -> LaunchSpec {
        let port = port.to_string();
        self.python("veyltrace_gateway", &["pair", "--json", "--host", LAN_HOST, "--port", port.as_str()])
    }
}

fn command(spec: &LaunchSpec) -> Command {
    let mut cmd = Command::new(&spec.program);
    cmd.args(&spec.args).current_dir(&spec.cwd).stdin(Stdio::null());
    for (key, value) in &spec.env {
        cmd.env(key, value);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(windows_sys::Win32::System::Threading::CREATE_NO_WINDOW);
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
        #[cfg(target_os = "linux")]
        {
            // Read before the fork. A child whose parent is already gone when it arms the signal
            // would never get it, so it checks that the shell is still its parent and gives up.
            let shell = std::process::id();
            // SAFETY: prctl and getppid are async-signal-safe, and the error is built without
            // allocating; nothing else runs between fork and exec here.
            unsafe {
                cmd.pre_exec(move || {
                    if libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM) == -1 {
                        return Err(io::Error::last_os_error());
                    }
                    if u32::try_from(libc::getppid()).ok() != Some(shell) {
                        return Err(io::Error::from_raw_os_error(libc::ESRCH));
                    }
                    Ok(())
                });
            }
        }
    }
    cmd
}

/// The thread every child process is started on (see the module comment). It lives until the
/// process exits: the channel's sender is kept in a static, so the thread's loop never ends.
mod spawner {
    use std::io;
    use std::panic::{self, AssertUnwindSafe};
    use std::sync::mpsc::{self, Sender};
    use std::sync::{Mutex, PoisonError};
    use std::thread;

    type Job = Box<dyn FnOnce() + Send>;

    static JOBS: Mutex<Option<Sender<Job>>> = Mutex::new(None);

    /// Run `job` on the spawner thread and return what it returns. The caller waits; `job` must
    /// not call `run` itself.
    pub fn run<T: Send + 'static>(job: impl FnOnce() -> T + Send + 'static) -> io::Result<T> {
        let (reply, answer) = mpsc::sync_channel(1);
        let job: Job = Box::new(move || {
            let _ = reply.send(job());
        });
        jobs()?.send(job).map_err(|_| stopped())?;
        answer.recv().map_err(|_| stopped())
    }

    /// The spawner's queue, starting the thread on first use.
    fn jobs() -> io::Result<Sender<Job>> {
        let mut jobs = JOBS.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(sender) = jobs.as_ref() {
            return Ok(sender.clone());
        }
        let (sender, queue) = mpsc::channel::<Job>();
        thread::Builder::new().name("veyltrace-spawner".to_owned()).spawn(move || {
            for job in queue {
                // A panicking job (only possible where panics unwind, as in tests) must not end
                // this thread: its children would get the parent-death signal. The caller sees
                // the dropped reply as an error.
                let _ = panic::catch_unwind(AssertUnwindSafe(job));
            }
        })?;
        *jobs = Some(sender.clone());
        Ok(sender)
    }

    fn stopped() -> io::Error {
        io::Error::other("the thread that starts the engine did not answer")
    }
}

/// A child process and, on Windows, the job object holding it and everything it starts.
struct Tree {
    child: Child,
    #[cfg(windows)]
    job: Option<job::Job>,
}

impl Tree {
    /// Start `cmd` on the spawner thread, whichever thread calls this.
    fn spawn(cmd: Command) -> io::Result<Tree> {
        spawner::run(move || Tree::spawn_here(cmd))?
    }

    fn spawn_here(mut cmd: Command) -> io::Result<Tree> {
        // `mut` only where the job setup may have to kill the child.
        #[cfg(windows)]
        let mut child = cmd.spawn()?;
        #[cfg(not(windows))]
        let child = cmd.spawn()?;
        #[cfg(windows)]
        let job = match job::Job::kill_on_close(&child) {
            Ok(job) => Some(job),
            Err(err) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(err);
            }
        };
        Ok(Tree {
            child,
            #[cfg(windows)]
            job,
        })
    }

    fn exited(&mut self) -> Option<ExitStatus> {
        self.child.try_wait().ok().flatten()
    }

    /// Kill the process and everything it started, then reap it.
    fn kill(&mut self) {
        #[cfg(windows)]
        drop(self.job.take()); // closing the job's last handle kills its processes
        #[cfg(unix)]
        // SAFETY: plain syscall on the process group this child leads (`process_group(0)`).
        unsafe {
            libc::kill(-(self.child.id() as libc::pid_t), libc::SIGKILL);
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// A running engine. Dropping it stops the process.
pub struct Engine {
    tree: Tree,
}

impl Engine {
    /// Start `spec`, with stdout and stderr appended to `log`.
    pub fn spawn(spec: &LaunchSpec, log: &Path) -> io::Result<Engine> {
        let out = File::options().create(true).append(true).open(log)?;
        let err = out.try_clone()?;
        let mut cmd = command(spec);
        cmd.stdout(out).stderr(err);
        Ok(Engine { tree: Tree::spawn(cmd)? })
    }

    /// The exit status once the process has ended.
    pub fn exited(&mut self) -> Option<ExitStatus> {
        self.tree.exited()
    }

    fn stop(&mut self) {
        if self.exited().is_some() {
            return;
        }
        #[cfg(unix)]
        {
            // TERM first so uvicorn shuts down cleanly; the KILL below follows a grace period.
            // SAFETY: plain syscall on the process group this child leads.
            unsafe { libc::kill(-(self.tree.child.id() as libc::pid_t), libc::SIGTERM) };
            let deadline = Instant::now() + STOP_GRACE;
            while Instant::now() < deadline {
                if self.exited().is_some() {
                    return;
                }
                thread::sleep(Duration::from_millis(50));
            }
        }
        self.tree.kill();
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stop();
    }
}

/// How long uvicorn gets to finish after SIGTERM (a priori: it closes idle connections at once).
#[cfg(unix)]
const STOP_GRACE: Duration = Duration::from_secs(3);

#[cfg(windows)]
mod job {
    //! A job object that kills its processes when its last handle closes.
    use std::io;
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    pub struct Job(HANDLE);

    // SAFETY: a job handle is a kernel object handle, usable from any thread.
    unsafe impl Send for Job {}

    impl Job {
        pub fn kill_on_close(child: &Child) -> io::Result<Job> {
            // SAFETY: documented Win32 calls; every handle is checked and closed by Drop.
            unsafe {
                let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if handle.is_null() {
                    return Err(io::Error::last_os_error());
                }
                let job = Job(handle);
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let size = u32::try_from(std::mem::size_of_val(&info)).map_err(io::Error::other)?;
                if SetInformationJobObject(
                    job.0,
                    JobObjectExtendedLimitInformation,
                    std::ptr::from_ref(&info).cast(),
                    size,
                ) == 0
                {
                    return Err(io::Error::last_os_error());
                }
                if AssignProcessToJobObject(job.0, child.as_raw_handle() as HANDLE) == 0 {
                    return Err(io::Error::last_os_error());
                }
                Ok(job)
            }
        }
    }

    impl Drop for Job {
        fn drop(&mut self) {
            // SAFETY: we own the handle; closing the last one kills the job's processes.
            unsafe { CloseHandle(self.0) };
        }
    }
}

/// The port for the next engine start, tested on the address the gateway will bind.
///
/// On loopback: the preferred port when it is free, else one the OS picks. On the local network
/// the preferred port is required: a paired phone saved an address with that port, so a silent
/// change would leave the phone (and the QR code just shown) pointing at nothing. A busy port
/// is then an `AddrInUse` error for the shell to explain.
pub fn choose_port(preferred: Option<u16>, lan: bool) -> io::Result<u16> {
    let host = if lan { Ipv4Addr::UNSPECIFIED } else { Ipv4Addr::LOCALHOST };
    let preferred = preferred.filter(|p| *p >= MIN_PREFERRED_PORT);
    if let Some(port) = preferred {
        match TcpListener::bind((host, port)) {
            Ok(_) => return Ok(port),
            Err(err) if lan => return Err(err),
            Err(_) => {}
        }
    }
    Ok(TcpListener::bind((host, 0))?.local_addr()?.port())
}

/// Ports below this are never reused from settings: they need privileges on Unix and include the
/// gateway's and Vite's fixed development ports.
const MIN_PREFERRED_PORT: u16 = 10_000;

/// Open `<dir>/<name>.log` for a new engine session; the previous session's log becomes
/// `<name>.1.log`.
pub fn rotate_log(dir: &Path, name: &str) -> io::Result<PathBuf> {
    fs::create_dir_all(dir)?;
    let current = dir.join(format!("{name}.log"));
    if current.exists() {
        fs::rename(&current, dir.join(format!("{name}.1.log")))?;
    }
    File::create(&current)?;
    Ok(current)
}

/// The last `max_lines` lines of a log (at most its last 64 KiB), for the error window.
pub fn log_tail(path: &Path, max_lines: usize) -> String {
    const MAX_BYTES: u64 = 64 * 1024;
    let Ok(mut file) = File::open(path) else {
        return String::new();
    };
    let len = file.metadata().map(|m| m.len()).unwrap_or(0);
    if file.seek(SeekFrom::Start(len.saturating_sub(MAX_BYTES))).is_err() {
        return String::new();
    }
    let mut bytes = Vec::new();
    if file.read_to_end(&mut bytes).is_err() {
        return String::new();
    }
    let text = String::from_utf8_lossy(&bytes).replace("\r\n", "\n");
    let lines: Vec<&str> = text.lines().collect();
    lines[lines.len().saturating_sub(max_lines)..].join("\n")
}

/// Run a one-shot engine command and return its exit code and combined output, killing it after
/// `timeout`.
pub fn run_capture(spec: &LaunchSpec, timeout: Duration) -> io::Result<(Option<i32>, String)> {
    let mut cmd = command(spec);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut tree = Tree::spawn(cmd)?;
    let readers = [
        tree.child.stdout.take().map(|s| Box::new(s) as Box<dyn Read + Send>),
        tree.child.stderr.take().map(|s| Box::new(s) as Box<dyn Read + Send>),
    ]
    .map(|stream| {
        thread::spawn(move || {
            let mut bytes = Vec::new();
            if let Some(mut stream) = stream {
                let _ = stream.read_to_end(&mut bytes);
            }
            bytes
        })
    });
    let deadline = Instant::now() + timeout;
    let status = loop {
        if let Some(status) = tree.exited() {
            break Some(status);
        }
        if Instant::now() >= deadline {
            tree.kill(); // the whole tree, so no grandchild keeps the pipes open
            break None;
        }
        thread::sleep(Duration::from_millis(50));
    };
    let mut output = String::new();
    for reader in readers {
        let bytes = reader.join().unwrap_or_default();
        output.push_str(&String::from_utf8_lossy(&bytes));
    }
    Ok((status.and_then(|s| s.code()), output))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{Mutex, MutexGuard, PoisonError};

    /// Held by a test while it starts a process, and by the test that closes a port and binds it
    /// again. A fork copies every open socket into the child until the child execs (`spawn`
    /// returns only after that), so a child another test starts at that moment can hold the
    /// closed port for a while, and the bind fails.
    static FORKS: Mutex<()> = Mutex::new(());

    fn no_forks() -> MutexGuard<'static, ()> {
        FORKS.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn env() -> EngineEnv {
        EngineEnv {
            python: PathBuf::from("rt/python/python.exe"),
            config_dir: PathBuf::from("home/config"),
            data_root: PathBuf::from("home/veyltrace-data"),
            console_dist: PathBuf::from("res/console"),
            code_commit: "0123456789abcdef0123456789abcdef01234567".into(),
            cwd: PathBuf::from("home"),
        }
    }

    fn get<'a>(spec: &'a LaunchSpec, key: &str) -> Option<&'a OsString> {
        spec.env.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    }

    #[test]
    fn gateway_runs_isolated_on_loopback_with_pins_and_paths() {
        let spec = env().gateway(51234, false);
        let args: Vec<_> = spec.args.iter().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(
            args,
            [
                "-I",
                "-X",
                "utf8",
                "-B",
                "-m",
                "veyltrace_gateway",
                "--port",
                "51234",
                "--console-dist",
                "res/console"
            ]
        );
        for pin in THREAD_PINS {
            assert_eq!(get(&spec, pin).unwrap(), "1");
        }
        assert_eq!(get(&spec, CONFIG_DIR_ENV).unwrap(), "home/config");
        assert_eq!(get(&spec, "VEYLTRACE_DATA").unwrap(), "home/veyltrace-data");
        assert_eq!(get(&spec, CODE_COMMIT_ENV).unwrap(), "0123456789abcdef0123456789abcdef01234567");
        assert_eq!(spec.cwd, PathBuf::from("home"));
    }

    #[test]
    fn lan_mode_adds_the_explicit_flag() {
        let spec = env().gateway(51234, true);
        let tail: Vec<_> = spec.args[8..].iter().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(tail, ["--console-dist", "res/console", "--host", "0.0.0.0", "--allow-lan"]);
    }

    #[test]
    fn unstamped_runtime_sets_no_commit() {
        let mut env = env();
        env.code_commit.clear();
        assert!(get(&env.gateway(1, false), CODE_COMMIT_ENV).is_none());
        let pair: Vec<_> = env.pair(51234).args.iter().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(
            pair[5..],
            ["veyltrace_gateway", "pair", "--json", "--host", "0.0.0.0", "--port", "51234"]
        );
    }

    #[test]
    fn preferred_port_is_reused_only_when_free_and_high() {
        let free = choose_port(None, false).unwrap();
        assert!(free > 0);
        let held = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let taken = held.local_addr().unwrap().port();
        if taken >= MIN_PREFERRED_PORT {
            assert_ne!(choose_port(Some(taken), false).unwrap(), taken);
        }
        assert_ne!(choose_port(Some(80), false).unwrap(), 80);
        drop(held);
    }

    #[test]
    fn lan_mode_keeps_the_paired_port_or_fails() {
        let _forks = no_forks();
        let held = TcpListener::bind((Ipv4Addr::UNSPECIFIED, 0)).unwrap();
        let taken = held.local_addr().unwrap().port();
        if taken >= MIN_PREFERRED_PORT {
            let err = choose_port(Some(taken), true).unwrap_err();
            assert_eq!(err.kind(), io::ErrorKind::AddrInUse);
        }
        drop(held);
        if taken >= MIN_PREFERRED_PORT {
            assert_eq!(choose_port(Some(taken), true).unwrap(), taken);
        }
        assert!(choose_port(None, true).unwrap() > 0);
    }

    #[test]
    fn logs_rotate_and_tail() {
        let dir = std::env::temp_dir().join(format!("vt-app-test-{}-logs", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let first = rotate_log(&dir, "engine").unwrap();
        fs::write(&first, "one\r\ntwo\r\nthree\n").unwrap();
        assert_eq!(log_tail(&first, 2), "two\nthree");
        let second = rotate_log(&dir, "engine").unwrap();
        assert_eq!(second, first);
        assert_eq!(fs::read_to_string(&second).unwrap(), "");
        assert_eq!(log_tail(&dir.join("engine.1.log"), 10), "one\ntwo\nthree");
        assert_eq!(log_tail(&dir.join("missing.log"), 10), "");
    }

    /// A stand-in engine: a process that runs for 30 s unless it is stopped.
    fn sleeper() -> LaunchSpec {
        let (program, args): (&str, &[&str]) =
            if cfg!(windows) { ("cmd", &["/C", "ping -n 30 127.0.0.1 >NUL"]) } else { ("sleep", &["30"]) };
        LaunchSpec {
            program: PathBuf::from(program),
            args: args.iter().map(OsString::from).collect(),
            env: vec![],
            cwd: std::env::temp_dir(),
        }
    }

    /// Long enough for a signal sent when a thread exits to have arrived (a priori: the kernel
    /// sends it during the thread's exit, so the child is gone within milliseconds).
    const SETTLE: Duration = Duration::from_millis(500);

    /// Start the stand-in engine on a thread of its own that ends at once, as `boot()`, Try
    /// again, the network toggle and a new pairing do.
    fn start_on_a_short_thread(log: &Path) -> Engine {
        let (spec, log) = (sleeper(), log.to_path_buf());
        let _forks = no_forks();
        thread::spawn(move || Engine::spawn(&spec, &log).unwrap()).join().unwrap()
    }

    #[test]
    fn every_child_starts_on_one_thread_that_outlives_its_callers() {
        let asked_from_a_short_thread =
            thread::spawn(|| spawner::run(|| thread::current().id()).unwrap()).join().unwrap();
        let asked_from_here = spawner::run(|| thread::current().id()).unwrap();
        assert_eq!(asked_from_a_short_thread, asked_from_here);
        assert_ne!(asked_from_here, thread::current().id());
        // A job that panics leaves the thread running.
        assert!(spawner::run(|| panic!("job panicked")).is_err());
        assert_eq!(spawner::run(|| thread::current().id()).unwrap(), asked_from_here);
    }

    #[test]
    fn an_engine_outlives_the_thread_that_started_it_across_restarts() {
        let dir = std::env::temp_dir().join(format!("vt-app-test-{}-lifetime", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let log = dir.join("engine.log");
        let mut engine = start_on_a_short_thread(&log);
        thread::sleep(SETTLE);
        assert!(engine.exited().is_none(), "the engine stopped when the thread that started it ended");
        for _restart in 0..2 {
            // A restart stops the running engine, then starts the next one on a new short thread.
            #[cfg(unix)]
            let previous = engine.tree.child.id();
            drop(engine);
            #[cfg(unix)]
            {
                // SAFETY: signal 0 only checks whether the process exists.
                let alive = unsafe { libc::kill(previous as libc::pid_t, 0) } == 0;
                assert!(!alive, "the previous engine is still running");
            }
            engine = start_on_a_short_thread(&log);
            thread::sleep(SETTLE);
            assert!(engine.exited().is_none(), "a restarted engine stopped with its thread");
        }
    }

    /// The engine still dies with the app: the signal is armed, and only the thread that starts
    /// the child decides when it fires. Started without the spawner, on a thread that ends at
    /// once, the child gets it as soon as that thread exits, as v1.0.0's engine did.
    #[cfg(target_os = "linux")]
    #[test]
    fn the_parent_death_signal_is_armed() {
        use std::os::unix::process::ExitStatusExt;
        let spec = sleeper();
        let forks = no_forks();
        let mut child = thread::spawn(move || command(&spec).spawn().unwrap()).join().unwrap();
        drop(forks);
        let deadline = Instant::now() + Duration::from_secs(10);
        let status = loop {
            if let Some(status) = child.try_wait().unwrap() {
                break status;
            }
            assert!(Instant::now() < deadline, "no parent-death signal within 10 s");
            thread::sleep(Duration::from_millis(20));
        };
        assert_eq!(status.signal(), Some(libc::SIGTERM));
    }

    #[test]
    fn capture_returns_code_and_output_and_times_out() {
        let _forks = no_forks();
        let (program, ok_args, slow_args): (&str, Vec<&str>, Vec<&str>) = if cfg!(windows) {
            ("cmd", vec!["/C", "echo hello & exit 3"], vec!["/C", "ping -n 30 127.0.0.1 >NUL"])
        } else {
            ("sh", vec!["-c", "echo hello; exit 3"], vec!["-c", "sleep 30"])
        };
        let spec = |args: &[&str]| LaunchSpec {
            program: PathBuf::from(program),
            args: args.iter().map(OsString::from).collect(),
            env: vec![],
            cwd: std::env::temp_dir(),
        };
        let (code, output) = run_capture(&spec(&ok_args), Duration::from_secs(20)).unwrap();
        assert_eq!(code, Some(3));
        assert!(output.contains("hello"));
        let started = Instant::now();
        let (code, _) = run_capture(&spec(&slow_args), Duration::from_millis(300)).unwrap();
        assert_eq!(code, None);
        assert!(started.elapsed() < Duration::from_secs(15));
    }
}
