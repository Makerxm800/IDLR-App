use base64::{Engine, engine::general_purpose::STANDARD};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, OpenOptions},
    io::{BufRead, BufReader, BufWriter, Read, Write},
    net::{TcpListener, TcpStream},
    path::{Component, Path, PathBuf},
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        Arc, Mutex, mpsc,
        atomic::{AtomicU64, Ordering},
    },
    thread,
    time::Duration,
};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_updater::UpdaterExt;

const APP_VERSION: &str = "2.3.0";
const MAX_HTTP_HEADER_BYTES: usize = 16 * 1024;
const MAX_HTTP_BODY_BYTES: usize = 1024 * 1024;
static TEMP_FILE_SEQUENCE: AtomicU64 = AtomicU64::new(0);

/// Cloneable so async commands can move a handle into `spawn_blocking`:
/// the worker conversation must never run on Tauri's main thread, where a
/// slow helper froze the whole window ("(Not Responding)" on Windows).
#[derive(Clone)]
struct AppState {
    data_dir: PathBuf,
    worker: Arc<Mutex<WorkerSlot>>,
    browser_url: Arc<Mutex<Option<String>>>,
    /// Last full /api/info body the worker produced. The UI asks for info
    /// at load, before the packaged helper has finished self-extracting;
    /// serving version/basics natively (and this cache once warm) keeps
    /// that first paint off the worker lock entirely.
    info_cache: Arc<Mutex<Option<Value>>>,
    app: AppHandle,
}

struct Worker {
    child: Child,
    input: BufWriter<ChildStdin>,
    /// Response lines from a dedicated reader thread, so a request can
    /// wait with a hard timeout instead of blocking in `read_line` forever.
    lines: mpsc::Receiver<String>,
    next_id: u64,
}

/// How long one worker request may take before IDLR gives up honestly
/// (503) and restarts the helper, instead of hanging the request forever.
/// Generous where the engine legitimately works (preview extraction,
/// yt-dlp update), tight where the answer is already known (progress).
fn worker_timeout(route: &str) -> Duration {
    match route {
        "/api/info" => Duration::from_secs(25),
        "/api/preview" | "/api/thumbnail" => Duration::from_secs(120),
        "/api/download" => Duration::from_secs(180),
        "/api/update-ytdlp" => Duration::from_secs(600),
        _ if route.starts_with("/api/progress-state/") => Duration::from_secs(20),
        _ => Duration::from_secs(60),
    }
}

enum WorkerWait {
    Timeout,
    Disconnected,
}

/// Wait for one worker response line, but never forever: this is the
/// exact wait that used to be an unbounded `read_line` on the main
/// thread and froze the window while the helper self-extracted.
fn wait_for_line(
    lines: &mpsc::Receiver<String>,
    timeout: Duration,
) -> Result<String, WorkerWait> {
    match lines.recv_timeout(timeout) {
        Ok(line) => Ok(line),
        Err(mpsc::RecvTimeoutError::Timeout) => Err(WorkerWait::Timeout),
        Err(mpsc::RecvTimeoutError::Disconnected) => Err(WorkerWait::Disconnected),
    }
}

/// The media worker is a helper process, not a reason for IDLR's window to
/// refuse to open. Keeping the worker optional means the UI always opens and
/// can explain what is wrong when the helper is missing.
struct WorkerSlot {
    worker: Option<Worker>,
    problem: Option<String>,
    restarts: u32,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct WorkerStatus {
    ok: bool,
    problem: Option<String>,
    restarts: u32,
    guidance: Option<String>,
}

const WORKER_GUIDANCE: &str = "Reinstall IDLR from its official GitHub release. If security software flagged the helper, keep it quarantined; do not restore it or add an antivirus exclusion. Report a suspected false positive to the security vendor and include the release link.";

#[derive(Deserialize)]
struct WorkerResponse {
    id: String,
    status: u16,
    body: Value,
}

#[derive(Serialize)]
struct ApiResponse {
    status: u16,
    body: Value,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct AppUpdateStatus {
    available: bool,
    current_version: String,
    version: Option<String>,
    notes: Option<String>,
}

impl Worker {
    fn start(app: &AppHandle) -> Result<Self, String> {
        let mut command;
        if cfg!(debug_assertions) {
            let script = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .ok_or("Could not locate the IDLR project directory.")?
                .join("download_worker.py");
            command = Command::new("python");
            command.arg(script);
            command.current_dir(
                PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                    .parent()
                    .ok_or("Could not locate the IDLR project directory.")?,
            );
        } else {
            #[cfg(target_os = "windows")]
            let worker_name = "idlr-worker.exe";
            #[cfg(not(target_os = "windows"))]
            let worker_name = "idlr-worker";
            let worker = app
                .path()
                .resource_dir()
                .map_err(|error| format!("Could not locate IDLR's download worker: {error}"))?
                .join("binaries")
                .join(worker_name);
            if !worker.is_file() {
                // Include the path so the user can identify which component is missing.
                return Err(format!(
                    "IDLR's download worker is missing: {}",
                    worker.display()
                ));
            }
            command = Command::new(worker);
        }
        // The worker (app.py) must agree with the shell about where accounts
        // and history live, portable folder included.
        if let Ok(data_dir) = app_data_dir() {
            command.env("IDLR_DATA_DIR", &data_dir);
        }
        if is_portable() {
            command.env("IDLR_PORTABLE", "1");
        }
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            // Piped (not null): the worker writes its diagnostics to stderr, and
            // keeping them makes "it just stopped" diagnosable. A reader thread
            // below drains the pipe so it can never fill up and stall the worker.
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut child = command
            .spawn()
            .map_err(|error| format!("Could not start IDLR's download worker: {error}"))?;
        let input = child
            .stdin
            .take()
            .ok_or("Could not open the download worker input.")?;
        let output = child
            .stdout
            .take()
            .ok_or("Could not open the download worker output.")?;
        let (line_tx, lines) = mpsc::channel::<String>();
        thread::Builder::new()
            .name("idlr-worker-stdout".into())
            .spawn(move || {
                let mut reader = BufReader::new(output);
                loop {
                    let mut line = String::new();
                    match reader.read_line(&mut line) {
                        Ok(0) | Err(_) => break,
                        Ok(_) => {
                            if line_tx.send(line).is_err() {
                                break;
                            }
                        }
                    }
                }
            })
            .map_err(|error| format!("Could not watch the download worker output: {error}"))?;
        if let Some(stderr) = child.stderr.take() {
            let watcher = thread::Builder::new()
                .name("idlr-worker-stderr".into())
                .spawn(move || {
                    let mut reader = BufReader::new(stderr);
                    let mut line = String::new();
                    loop {
                        line.clear();
                        match reader.read_line(&mut line) {
                            Ok(0) | Err(_) => break,
                            Ok(_) => {
                                let text = line.trim_end();
                                if !text.is_empty() {
                                    log::info!("[worker] {text}");
                                }
                            }
                        }
                    }
                });
            // Losing the watcher only costs diagnostics, never correctness.
            if let Err(error) = watcher {
                log::warn!("Could not watch IDLR's worker output: {error}");
            }
        }
        Ok(Self {
            child,
            input: BufWriter::new(input),
            lines,
            next_id: 0,
        })
    }

    fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    fn request(
        &mut self,
        method: &str,
        path: &str,
        body: Option<Value>,
        timeout: Duration,
    ) -> Result<ApiResponse, String> {
        if self
            .child
            .try_wait()
            .map_err(|error| error.to_string())?
            .is_some()
        {
            return Err(
                "IDLR's download worker stopped unexpectedly. Restart IDLR and try again.".into(),
            );
        }
        self.next_id += 1;
        let id = self.next_id.to_string();
        let message = json!({"id": id, "method": method, "path": path, "body": body});
        serde_json::to_writer(&mut self.input, &message).map_err(|error| error.to_string())?;
        self.input
            .write_all(b"\n")
            .map_err(|error| error.to_string())?;
        self.input.flush().map_err(|error| error.to_string())?;

        let line = match wait_for_line(&self.lines, timeout) {
            Ok(line) => line,
            Err(WorkerWait::Timeout) => {
                // The helper may still answer later; that late line would be
                // read as the *next* request's response. Kill it so the slot
                // restarts a clean helper instead of desyncing forever.
                let _ = self.child.kill();
                let _ = self.child.wait();
                return Err(format!(
                    "IDLR's download helper timed out after {}s and was restarted.",
                    timeout.as_secs()
                ));
            }
            Err(WorkerWait::Disconnected) => {
                return Err("IDLR's download worker closed its response stream.".into());
            }
        };
        if line.is_empty() {
            return Err("IDLR's download worker closed its response stream.".into());
        }
        let response: WorkerResponse = serde_json::from_str(&line)
            .map_err(|error| format!("Invalid worker response: {error}"))?;
        if response.id != id {
            return Err("IDLR's download worker returned an out-of-order response.".into());
        }
        Ok(ApiResponse {
            status: response.status,
            body: response.body,
        })
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl WorkerSlot {
    fn start(app: &AppHandle) -> Self {
        match Worker::start(app) {
            Ok(worker) => Self {
                worker: Some(worker),
                problem: None,
                restarts: 0,
            },
            Err(error) => {
                log::error!("IDLR's media worker could not start: {error}");
                Self {
                    worker: None,
                    problem: Some(error),
                    restarts: 0,
                }
            }
        }
    }

    /// Talk to the worker, restarting it first when it is gone.
    ///
    /// A worker that exited (crash, or a security product removing the file
    /// while IDLR was open) used to leave every later request failing with the
    /// same "restart IDLR" message. Restarting is cheap and self-heals the app.
    fn request(
        &mut self,
        app: &AppHandle,
        method: &str,
        path: &str,
        body: Option<Value>,
        timeout: Duration,
    ) -> Result<ApiResponse, String> {
        if let Some(worker) = self.worker.as_mut() {
            if worker.is_alive() {
                let result = worker.request(method, path, body, timeout);
                if result.is_err() {
                    // Timed out (killed above) or stream broke: never reuse
                    // a helper whose response stream may be out of sync.
                    self.worker = None;
                }
                return result;
            }
            log::warn!("IDLR's media worker had exited; starting another one.");
        }
        // Drop the dead handle before borrowing self again to replace it.
        self.worker = None;
        let worker = Worker::start(app).map_err(|error| {
            self.problem = Some(error.clone());
            error
        })?;
        self.worker = Some(worker);
        self.problem = None;
        self.restarts += 1;
        let result = self
            .worker
            .as_mut()
            .ok_or("IDLR's media worker is not available.")?
            .request(method, path, body, timeout);
        if result.is_err() {
            self.worker = None;
        }
        result
    }

    fn status(&mut self) -> WorkerStatus {
        // Probe the child process rather than trusting our own handle: a worker
        // that exited on its own (or whose file was removed underneath it by a
        // security product) still sits in the Option, and reporting that as
        // healthy would hide the very problem the banner exists to explain.
        let healthy = match self.worker.as_mut() {
            Some(worker) => worker.is_alive(),
            None => false,
        };
        if !healthy && self.problem.is_none() {
            self.problem = Some("IDLR's download helper stopped running.".to_string());
        }
        WorkerStatus {
            ok: healthy,
            problem: self.problem.clone(),
            restarts: self.restarts,
            guidance: if healthy {
                None
            } else {
                Some(WORKER_GUIDANCE.to_string())
            },
        }
    }
}

/// The portable Windows zip carries this marker beside the exe. Its presence
/// is the whole detection: no registry, no installer record to disagree with.
const PORTABLE_MARKER: &str = "IDLR-portable.txt";

fn portable_dir() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?.to_path_buf();
    dir.join(PORTABLE_MARKER).is_file().then_some(dir)
}

fn is_portable() -> bool {
    portable_dir().is_some()
}

fn app_data_dir() -> Result<PathBuf, String> {
    // Portable: data travels with the folder (IDLR-Data beside the exe). If
    // that spot is not writable (read-only media, Program Files), fall back
    // to the profile folder instead of refusing to open.
    if let Some(dir) = portable_dir() {
        let path = dir.join("IDLR-Data");
        if fs::create_dir_all(&path).is_ok() {
            return Ok(path);
        }
        log::warn!("Portable data folder is not writable; using the profile folder.");
    }
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .ok_or("Could not find the current user's home directory.")?;
    let path = PathBuf::from(home).join(".idlr_app");
    fs::create_dir_all(&path)
        .map_err(|error| format!("Could not open IDLR data folder: {error}"))?;
    Ok(path)
}

fn read_json(path: &Path, fallback: Value) -> Result<Value, String> {
    match fs::read(path) {
        Ok(bytes) => serde_json::from_slice(&bytes)
            .map_err(|error| format!("Could not read {}: {error}", path.display())),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(fallback),
        Err(error) => Err(format!("Could not read {}: {error}", path.display())),
    }
}

fn write_json(path: &Path, value: &Value) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|error| error.to_string())?;
    let file_name = path
        .file_name()
        .ok_or_else(|| "Could not determine the IDLR data file name.".to_string())?
        .to_string_lossy();
    let (temp_path, mut file) = (0..8)
        .find_map(|_| {
            let sequence = TEMP_FILE_SEQUENCE.fetch_add(1, Ordering::Relaxed);
            let temp_path = path.with_file_name(format!(
                ".{file_name}.{}.{}.tmp",
                std::process::id(),
                sequence
            ));
            match OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(&temp_path)
            {
                Ok(file) => Some(Ok((temp_path, file))),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => None,
                Err(error) => Some(Err(error)),
            }
        })
        .transpose()
        .map_err(|error| format!("Could not create temporary IDLR data file: {error}"))?
        .ok_or_else(|| "Could not create a unique temporary IDLR data file.".to_string())?;

    if let Err(error) = file.write_all(&bytes).and_then(|()| file.sync_all()) {
        drop(file);
        let _ = fs::remove_file(&temp_path);
        return Err(format!("Could not save IDLR data: {error}"));
    }
    drop(file);
    if let Err(error) = replace_file(&temp_path, path) {
        let _ = fs::remove_file(&temp_path);
        return Err(format!("Could not finish saving IDLR data: {error}"));
    }
    Ok(())
}

#[cfg(not(windows))]
fn replace_file(temp_path: &Path, path: &Path) -> std::io::Result<()> {
    fs::rename(temp_path, path)
}

#[cfg(windows)]
fn replace_file(temp_path: &Path, path: &Path) -> std::io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::{
        MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH, MoveFileExW,
    };

    let temp_path: Vec<u16> = temp_path.as_os_str().encode_wide().chain(Some(0)).collect();
    let path: Vec<u16> = path.as_os_str().encode_wide().chain(Some(0)).collect();
    let result = unsafe {
        MoveFileExW(
            temp_path.as_ptr(),
            path.as_ptr(),
            MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
        )
    };
    if result == 0 {
        Err(std::io::Error::last_os_error())
    } else {
        Ok(())
    }
}

fn accounts_path(state: &AppState) -> PathBuf {
    state.data_dir.join("accounts.json")
}

fn history_path(state: &AppState) -> PathBuf {
    state.data_dir.join("history.json")
}

fn read_accounts(state: &AppState) -> Result<Map<String, Value>, String> {
    let value = read_json(&accounts_path(state), json!({}))?;
    value
        .as_object()
        .cloned()
        .ok_or_else(|| "IDLR account data is not a valid object.".to_string())
}

fn save_accounts(state: &AppState, accounts: &Map<String, Value>) -> Result<(), String> {
    write_json(&accounts_path(state), &Value::Object(accounts.clone()))
}

fn api_reply(status: u16, body: Value) -> ApiResponse {
    ApiResponse { status, body }
}

fn error_reply(status: u16, message: impl Into<String>) -> ApiResponse {
    api_reply(status, json!({"error": message.into()}))
}

fn get_string<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn user_response(email: &str, account: &Value) -> ApiResponse {
    api_reply(
        200,
        json!({
            "ok": true,
            "name": get_string(account, "name"),
            "email": email,
            "username": account.get("username").and_then(Value::as_str).unwrap_or(""),
            "bio": account.get("bio").and_then(Value::as_str).unwrap_or(""),
            "avatar": account.get("avatar").and_then(Value::as_str).unwrap_or(""),
            "banner": account.get("banner").and_then(Value::as_str).unwrap_or(""),
            "method": account.get("method").and_then(Value::as_str).unwrap_or("email"),
            "prefs": account.get("prefs").cloned().unwrap_or_else(|| json!({})),
            "joined": account.get("joined").and_then(Value::as_str).unwrap_or("")
        }),
    )
}

fn query_value(url: &str, key: &str) -> String {
    url.split_once('?')
        .map(|(_, query)| {
            url::form_urlencoded::parse(query.as_bytes())
                .find(|(name, _)| name == key)
                .map(|(_, value)| value.into_owned())
                .unwrap_or_default()
        })
        .unwrap_or_default()
}

fn request_path(url: &str) -> &str {
    url.split_once('?').map_or(url, |(path, _)| path)
}

fn browser_request_allowed(headers: &[(String, String)], port: u16) -> bool {
    let host = headers
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case("host"))
        .map(|(_, value)| value.as_str());
    let origin = headers
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case("origin"))
        .map(|(_, value)| value.as_str());
    let fetch_site = headers
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case("sec-fetch-site"))
        .map(|(_, value)| value.as_str());
    let allowed_hosts = [format!("127.0.0.1:{port}"), format!("localhost:{port}")];

    host.is_some_and(|host| allowed_hosts.iter().any(|allowed| host == allowed))
        && origin.is_none_or(|origin| {
            allowed_hosts
                .iter()
                .any(|host| origin == format!("http://{host}"))
        })
        && fetch_site.is_none_or(|site| site != "cross-site")
}

fn http_response(
    stream: &mut TcpStream,
    status: u16,
    content_type: &str,
    body: &[u8],
) -> std::io::Result<()> {
    let reason = match status {
        200 => "OK",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        413 => "Payload Too Large",
        500 => "Internal Server Error",
        _ => "Error",
    };
    write!(
        stream,
        "HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\nConnection: close\r\nX-Content-Type-Options: nosniff\r\nCache-Control: no-store\r\n\r\n",
        body.len()
    )?;
    stream.write_all(body)
}

fn browser_assets_dir(app: &AppHandle) -> Result<PathBuf, String> {
    #[cfg(debug_assertions)]
    {
        let _ = app;
        Ok(PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .ok_or("Could not locate the IDLR project directory.")?
            .join("frontend-dist"))
    }
    #[cfg(not(debug_assertions))]
    {
        app.path()
            .resource_dir()
            .map(|path| path.join("browser-ui"))
            .map_err(|error| format!("Could not locate IDLR's browser interface: {error}"))
    }
}

fn read_http_request(
    stream: &mut TcpStream,
) -> std::io::Result<(String, String, Vec<(String, String)>, Vec<u8>)> {
    stream.set_read_timeout(Some(Duration::from_secs(5)))?;
    let mut request_bytes = Vec::new();
    let mut chunk = [0u8; 4096];
    let header_end = loop {
        if let Some(position) = request_bytes
            .windows(4)
            .position(|window| window == b"\r\n\r\n")
        {
            break position + 4;
        }
        if request_bytes.len() >= MAX_HTTP_HEADER_BYTES {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                "HTTP headers exceed the size limit.",
            ));
        }
        let count = stream.read(&mut chunk)?;
        if count == 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::UnexpectedEof,
                "HTTP request ended before its headers.",
            ));
        }
        request_bytes.extend_from_slice(&chunk[..count]);
    };
    if header_end > MAX_HTTP_HEADER_BYTES {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "HTTP headers exceed the size limit.",
        ));
    }
    let header_text = std::str::from_utf8(&request_bytes[..header_end - 4])
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
    let mut lines = header_text.split("\r\n");
    let request_line = lines.next().ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::InvalidData, "Missing request line.")
    })?;
    let mut request_parts = request_line.split_whitespace();
    let method = request_parts.next().ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::InvalidData, "Invalid request line.")
    })?;
    let target = request_parts.next().ok_or_else(|| {
        std::io::Error::new(std::io::ErrorKind::InvalidData, "Invalid request target.")
    })?;
    if request_parts.next().is_none() || request_parts.next().is_some() {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "Invalid HTTP version.",
        ));
    }
    let headers = lines
        .filter_map(|line| {
            let (name, value) = line.split_once(':')?;
            Some((name.trim().to_string(), value.trim().to_string()))
        })
        .collect::<Vec<_>>();
    if headers
        .iter()
        .any(|(name, value)| name.eq_ignore_ascii_case("transfer-encoding") && !value.is_empty())
    {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "Chunked requests are not supported.",
        ));
    }
    let body_length = headers
        .iter()
        .find(|(name, _)| name.eq_ignore_ascii_case("content-length"))
        .map(|(_, value)| value.parse::<usize>())
        .transpose()
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?
        .unwrap_or(0);
    if body_length > MAX_HTTP_BODY_BYTES {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidData,
            "HTTP request body exceeds the size limit.",
        ));
    }
    let mut body = request_bytes[header_end..].to_vec();
    if body.len() > body_length {
        body.truncate(body_length);
    }
    while body.len() < body_length {
        let remaining = body_length - body.len();
        let mut next = vec![0; remaining.min(chunk.len())];
        let count = stream.read(&mut next)?;
        if count == 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::UnexpectedEof,
                "HTTP request body ended early.",
            ));
        }
        body.extend_from_slice(&next[..count]);
    }
    Ok((method.to_uppercase(), target.to_string(), headers, body))
}

fn serve_browser_request(mut stream: TcpStream, app: AppHandle, assets: PathBuf, port: u16) {
    let result = (|| -> Result<(), String> {
        let (method, target, headers, body) = read_http_request(&mut stream)
            .map_err(|error| format!("Could not read browser request: {error}"))?;
        if !browser_request_allowed(&headers, port) {
            http_response(&mut stream, 403, "text/plain; charset=utf-8", b"Forbidden")
                .map_err(|error| error.to_string())?;
            return Ok(());
        }
        if target.starts_with("/api/") {
            if method != "GET" && method != "POST" && method != "DELETE" {
                http_response(
                    &mut stream,
                    405,
                    "application/json; charset=utf-8",
                    br#"{"error":"Method not allowed."}"#,
                )
                .map_err(|error| error.to_string())?;
                return Ok(());
            }
            if method != "GET" {
                let origin_present = headers
                    .iter()
                    .any(|(name, _)| name.eq_ignore_ascii_case("origin"));
                let json_content_type = headers
                    .iter()
                    .find(|(name, _)| name.eq_ignore_ascii_case("content-type"))
                    .is_some_and(|(_, value)| {
                        value.split(';').next().is_some_and(|mime| {
                            mime.trim().eq_ignore_ascii_case("application/json")
                        })
                    });
                if !origin_present || (!body.is_empty() && !json_content_type) {
                    http_response(
                        &mut stream,
                        403,
                        "application/json; charset=utf-8",
                        br#"{"error":"Browser API requests must come from the IDLR page."}"#,
                    )
                    .map_err(|error| error.to_string())?;
                    return Ok(());
                }
            }
            let request_body = if body.is_empty() {
                Value::Null
            } else {
                match serde_json::from_slice::<Value>(&body) {
                    Ok(value) => value,
                    Err(error) => {
                        let response = json!({"error": format!("Invalid JSON request: {error}")});
                        http_response(
                            &mut stream,
                            400,
                            "application/json; charset=utf-8",
                            response.to_string().as_bytes(),
                        )
                        .map_err(|error| error.to_string())?;
                        return Ok(());
                    }
                }
            };
            let response = if request_path(&target) == "/api/app-update" {
                tauri::async_runtime::block_on(app_update_api(&app, &method, request_body))
                    .unwrap_or_else(|error| error_reply(500, error))
            } else {
                api_request_for_state(&app.state::<AppState>(), &method, &target, request_body)
                    .unwrap_or_else(|error| error_reply(500, error))
            };
            http_response(
                &mut stream,
                response.status,
                "application/json; charset=utf-8",
                response.body.to_string().as_bytes(),
            )
            .map_err(|error| error.to_string())?;
            return Ok(());
        }
        if method != "GET" && method != "HEAD" {
            http_response(
                &mut stream,
                405,
                "text/plain; charset=utf-8",
                b"Method not allowed",
            )
            .map_err(|error| error.to_string())?;
            return Ok(());
        }
        let path = request_path(&target);
        // Bundled IDLR fonts: only plain font filenames under assets/fonts,
        // never a path escape out of the browser-ui folder.
        let font_name = path.strip_prefix("/assets/fonts/").filter(|name| {
            !name.is_empty()
                && name.ends_with(".woff2")
                && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '.')
                && !name.contains("..")
        });
        let (asset_path, content_type) = match path {
            "/" | "/index.html" => (assets.join("index.html"), "text/html; charset=utf-8"),
            "/favicon.svg" => (assets.join("favicon.svg"), "image/svg+xml"),
            _ => match font_name {
                Some(name) => (assets.join("assets").join("fonts").join(name), "font/woff2"),
                None => {
                    http_response(&mut stream, 404, "text/plain; charset=utf-8", b"Not found")
                        .map_err(|error| error.to_string())?;
                    return Ok(());
                }
            },
        };
        let asset = fs::read(&asset_path).map_err(|error| {
            format!("Could not read browser asset {}: {error}", asset_path.display())
        })?;
        http_response(
            &mut stream,
            200,
            content_type,
            if method == "HEAD" { &[] } else { &asset },
        )
        .map_err(|error| error.to_string())?;
        Ok(())
    })();
    if let Err(error) = result {
        log::warn!("Browser bridge request failed: {error}");
        let _ = http_response(
            &mut stream,
            400,
            "text/plain; charset=utf-8",
            b"Invalid browser request",
        );
    }
}

fn browser_server(app: AppHandle, listener: TcpListener, assets: PathBuf, port: u16) {
    for incoming in listener.incoming() {
        match incoming {
            Ok(stream) => {
                let app = app.clone();
                let assets = assets.clone();
                if let Err(error) = thread::Builder::new()
                    .name("idlr-browser-request".into())
                    .spawn(move || serve_browser_request(stream, app, assets, port))
                {
                    log::error!("Could not process browser request: {error}");
                }
            }
            Err(error) => log::error!("IDLR browser bridge listener failed: {error}"),
        }
    }
}

fn open_browser(url: &str) -> std::io::Result<()> {
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        Command::new("explorer.exe")
            .arg(url)
            .creation_flags(0x08000000)
            .spawn()
            .map(|_| ())
    }
    #[cfg(target_os = "macos")]
    {
        Command::new("open").arg(url).spawn().map(|_| ())
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open").arg(url).spawn().map(|_| ())
    }
}

fn image_digest(value: &str) -> Option<String> {
    let (mime, encoded) = value.split_once(";base64,")?;
    let mime = mime.strip_prefix("data:")?;
    if !matches!(mime, "image/png" | "image/jpeg" | "image/webp") || encoded.len() > 350_000 {
        return None;
    }
    let bytes = STANDARD.decode(encoded).ok()?;
    let valid = match mime {
        "image/png" => bytes.starts_with(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg" => bytes.starts_with(b"\xff\xd8\xff"),
        "image/webp" => bytes.starts_with(b"RIFF") && bytes.get(8..12) == Some(b"WEBP"),
        _ => false,
    };
    if !valid || bytes.is_empty() || bytes.len() > 250 * 1024 {
        return None;
    }
    let digest = Sha256::digest(value.as_bytes());
    Some(format!("{digest:x}"))
}

fn expand_save_path(raw: &str) -> PathBuf {
    let home = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_default();
    let mut path = raw.trim().trim_matches('"').trim_matches('\'').to_string();
    path = path
        .replace("%USERPROFILE%", &home)
        .replace("%HOME%", &home);
    if path == "~" {
        path = home.clone();
    } else if let Some(rest) = path.strip_prefix("~/").or_else(|| path.strip_prefix("~\\")) {
        path = PathBuf::from(home)
            .join(rest)
            .to_string_lossy()
            .into_owned();
    }
    PathBuf::from(path)
}

fn default_download_dir() -> PathBuf {
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    home.join("Downloads")
}

fn normalized_reveal_path(path: &Path) -> PathBuf {
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir().unwrap_or_default().join(path)
    };
    let resolved = fs::canonicalize(&absolute).unwrap_or(absolute);
    let mut normalized = PathBuf::new();
    for component in resolved.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                normalized.pop();
            }
            other => normalized.push(other.as_os_str()),
        }
    }
    normalized
}

fn reveal_path_key(path: &Path) -> String {
    let normalized = normalized_reveal_path(path);
    let value = normalized.to_string_lossy().into_owned();
    if cfg!(windows) {
        value.to_lowercase()
    } else {
        value
    }
}

fn reveal_path_is_within(path: &Path, folder: &Path) -> bool {
    let path = reveal_path_key(path);
    let folder = reveal_path_key(folder);
    if path == folder {
        return true;
    }
    let separator = std::path::MAIN_SEPARATOR;
    let prefix = if folder.ends_with(separator) {
        folder
    } else {
        format!("{folder}{separator}")
    };
    path.starts_with(&prefix)
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum RevealTarget {
    File(PathBuf),
    Folder(PathBuf),
}

fn resolve_reveal_target(
    user: &str,
    url: &str,
    requested_folder: &str,
    accounts: &Map<String, Value>,
    history: &[Value],
) -> Result<RevealTarget, (u16, String)> {
    let user = user.trim().to_lowercase();
    if !url.is_empty() {
        if let Some(entry) = history.iter().find(|entry| {
            get_string(entry, "user").eq_ignore_ascii_case(&user)
                && get_string(entry, "url") == url
        }) {
            let folder_raw = get_string(entry, "folder").trim();
            let folder = (!folder_raw.is_empty())
                .then(|| normalized_reveal_path(&expand_save_path(folder_raw)));
            let file_raw = get_string(entry, "file").trim();
            if !file_raw.is_empty() {
                let file = normalized_reveal_path(&expand_save_path(file_raw));
                let is_safe_file = folder
                    .as_ref()
                    .is_some_and(|folder| reveal_path_is_within(&file, folder));
                if is_safe_file && file.is_file() {
                    return Ok(RevealTarget::File(file));
                }
            }
            if let Some(folder) = folder.filter(|folder| folder.is_dir()) {
                return Ok(RevealTarget::Folder(folder));
            }
            return Err((
                404,
                "IDLR can't find that file any more — it may have been moved, renamed, or deleted."
                    .to_string(),
            ));
        }
    }

    let account = accounts.get(&user);
    let prefs = account
        .and_then(|account| account.get("prefs"))
        .and_then(Value::as_object);
    let saved_folder = prefs
        .and_then(|prefs| prefs.get("savepath").or_else(|| prefs.get("path")))
        .and_then(Value::as_str)
        .unwrap_or_default()
        .trim();

    let mut allowed = vec![default_download_dir()];
    if !saved_folder.is_empty() {
        allowed.push(expand_save_path(saved_folder));
    }
    allowed.extend(history.iter().filter_map(|entry| {
        if get_string(entry, "user").eq_ignore_ascii_case(&user) {
            let folder = get_string(entry, "folder").trim();
            (!folder.is_empty()).then(|| expand_save_path(folder))
        } else {
            None
        }
    }));

    let requested_folder = requested_folder.trim();
    let target = if requested_folder.is_empty() {
        if saved_folder.is_empty() {
            default_download_dir()
        } else {
            expand_save_path(saved_folder)
        }
    } else {
        let requested = expand_save_path(requested_folder);
        let requested_key = reveal_path_key(&requested);
        if !allowed.iter().any(|allowed| reveal_path_key(allowed) == requested_key) {
            return Err((
                404,
                "IDLR only opens folders it saves into. Yours are the Downloads folder and the one shown in Settings > Download folder."
                    .to_string(),
            ));
        }
        requested
    };
    let target = normalized_reveal_path(&target);
    if !target.is_dir() {
        return Err((
            404,
            "That save folder does not exist any more — choose it again in Settings and IDLR will create it."
                .to_string(),
        ));
    }
    Ok(RevealTarget::Folder(target))
}

fn validate_save_path(raw: &str) -> ApiResponse {
    if raw.trim().is_empty() {
        return error_reply(400, "Enter a folder path.");
    }
    let path = expand_save_path(raw);
    if let Err(error) = fs::create_dir_all(&path) {
        return error_reply(
            400,
            format!("Cannot create save folder '{}': {error}", path.display()),
        );
    }
    let mut probe = None;
    for attempt in 0..8 {
        let candidate = path.join(format!(
            ".idlr_write_test_{}_{}",
            std::process::id(),
            attempt
        ));
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&candidate)
        {
            Ok(mut file) => {
                if let Err(error) = file.write_all(b"ok") {
                    let _ = fs::remove_file(&candidate);
                    return error_reply(400, format!("Save folder is not writable: {error}"));
                }
                probe = Some(candidate);
                break;
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return error_reply(400, format!("Save folder is not writable: {error}")),
        }
    }
    let Some(probe) = probe else {
        return error_reply(400, "Could not verify that the save folder is writable.");
    };
    if let Err(error) = fs::remove_file(probe) {
        return error_reply(
            400,
            format!("Could not clean up the save-folder check: {error}"),
        );
    }
    api_reply(200, json!({"path": path.to_string_lossy()}))
}

fn account_request(
    state: &AppState,
    method: &str,
    url: &str,
    path: &str,
    body: &Value,
) -> Result<Option<ApiResponse>, String> {
    let account_route = matches!(
        path,
        "/api/register"
            | "/api/login"
            | "/api/google-login"
            | "/api/accounts"
            | "/api/profile"
            | "/api/profile/images"
            | "/api/prefs"
            | "/api/delete-account"
    );
    if !account_route {
        return Ok(None);
    }
    let mut accounts = read_accounts(state)?;
    let email = get_string(body, "email").trim().to_lowercase();
    let reply = match (method, path) {
        ("POST", "/api/register") => {
            let password = get_string(body, "password");
            let name = get_string(body, "name").trim();
            if !email.contains('@') {
                error_reply(400, "Invalid email")
            } else if password.chars().count() < 6 {
                error_reply(400, "Password must be 6+ characters")
            } else if name.is_empty() {
                error_reply(400, "Name required")
            } else if accounts.contains_key(&email) {
                error_reply(409, "Account already exists")
            } else {
                let account = json!({
                    "name": name,
                    "pw_hash": format!("{:x}", Sha256::digest(password.as_bytes())),
                    "joined": chrono::Local::now().format("%Y-%m-%d").to_string(),
                    "method": "email",
                    "prefs": {},
                    "username": "",
                    "bio": "",
                    "avatar": "",
                    "banner": "",
                    "image_history": []
                });
                accounts.insert(email.clone(), account.clone());
                save_accounts(state, &accounts)?;
                user_response(&email, &account)
            }
        }
        ("POST", "/api/login") => {
            let password_hash = format!(
                "{:x}",
                Sha256::digest(get_string(body, "password").as_bytes())
            );
            match accounts.get(&email) {
                None => error_reply(404, "No account with this email"),
                Some(account) if get_string(account, "pw_hash") != password_hash => {
                    error_reply(401, "Wrong password")
                }
                Some(account) => user_response(&email, account),
            }
        }
        ("POST", "/api/google-login") => {
            if !email.contains('@') {
                error_reply(400, "Invalid Gmail")
            } else {
                if !accounts.contains_key(&email) {
                    let name = email
                        .split('@')
                        .next()
                        .unwrap_or_default()
                        .replace('.', " ")
                        .split_whitespace()
                        .map(|part| {
                            let mut chars = part.chars();
                            chars
                                .next()
                                .map(|first| {
                                    first.to_uppercase().collect::<String>() + chars.as_str()
                                })
                                .unwrap_or_default()
                        })
                        .collect::<Vec<_>>()
                        .join(" ");
                    accounts.insert(
                        email.clone(),
                        json!({
                            "name": name,
                            "pw_hash": "",
                            "joined": chrono::Local::now().format("%Y-%m-%d").to_string(),
                            "method": "google",
                            "prefs": {},
                            "username": "",
                            "bio": "",
                            "avatar": "",
                            "banner": "",
                            "image_history": []
                        }),
                    );
                    save_accounts(state, &accounts)?;
                }
                user_response(&email, &accounts[&email])
            }
        }
        ("GET", "/api/accounts") => {
            let list = accounts
                .iter()
                .map(|(email, account)| {
                    json!({
                        "email": email,
                        "name": get_string(account, "name"),
                        "method": account.get("method").and_then(Value::as_str).unwrap_or("email"),
                        "avatar": account.get("avatar").and_then(Value::as_str).unwrap_or("")
                    })
                })
                .collect::<Vec<_>>();
            api_reply(200, json!(list))
        }
        ("POST", "/api/profile") => {
            let email = get_string(body, "user").trim().to_lowercase();
            match accounts.get_mut(&email) {
                None => error_reply(404, "User not found"),
                Some(account) => {
                    for field in ["name", "username", "bio"] {
                        if let Some(value) = body.get(field) {
                            if !value.is_string() {
                                return Ok(Some(error_reply(400, "Profile fields must be text.")));
                            }
                            let value = value.as_str().unwrap_or_default().trim();
                            let limit = match field {
                                "name" => 40,
                                "username" => 24,
                                _ => 160,
                            };
                            let value: String = value.chars().take(limit).collect();
                            if field != "name" || !value.is_empty() {
                                account[field] = json!(value);
                            }
                        }
                    }
                    for field in ["avatar", "banner"] {
                        if let Some(value) = body.get(field) {
                            let Some(value) = value.as_str() else {
                                return Ok(Some(error_reply(
                                    400,
                                    "Images must be PNG, JPEG, or WebP.",
                                )));
                            };
                            if !value.is_empty() && image_digest(value).is_none() {
                                return Ok(Some(error_reply(
                                    400,
                                    "Choose a valid PNG, JPEG, or WebP image smaller than 250 KB.",
                                )));
                            }
                            account[field] = json!(value);
                        }
                    }
                    if let Some(images) = body.get("image_history") {
                        let Some(images) = images.as_array() else {
                            return Ok(Some(error_reply(400, "Invalid image history entry.")));
                        };
                        if images.len() > 12 {
                            return Ok(Some(error_reply(
                                400,
                                "Image history can contain up to 12 images.",
                            )));
                        }
                        let mut seen = std::collections::HashSet::new();
                        let mut clean = Vec::new();
                        for image in images {
                            let data = get_string(image, "data");
                            let Some(digest) = image_digest(data) else {
                                return Ok(Some(error_reply(400, "Invalid image history entry.")));
                            };
                            if seen.insert(digest.clone()) {
                                clean.push(json!({
                                    "id": &digest[..16],
                                    "data": data,
                                    "added": image.get("added").and_then(Value::as_str).filter(|s| !s.is_empty())
                                        .map(str::to_string)
                                        .unwrap_or_else(|| chrono::Local::now().format("%Y-%m-%d %H:%M").to_string())
                                }));
                            }
                        }
                        account["image_history"] = json!(clean);
                    }
                    let account = account.clone();
                    save_accounts(state, &accounts)?;
                    user_response(&email, &account)
                }
            }
        }
        ("POST", "/api/prefs") => {
            let email = get_string(body, "user").trim().to_lowercase();
            match accounts.get_mut(&email) {
                None => error_reply(404, "User not found"),
                Some(account) => {
                    account["prefs"] = body.get("prefs").cloned().unwrap_or_else(|| json!({}));
                    save_accounts(state, &accounts)?;
                    api_reply(200, json!({"ok": true}))
                }
            }
        }
        ("GET", "/api/profile/images") => {
            let email = query_value(url, "user");
            match accounts.get(&email) {
                Some(account) => api_reply(
                    200,
                    json!({"images": account.get("image_history").cloned().unwrap_or_else(|| json!([]))}),
                ),
                None => error_reply(404, "User not found"),
            }
        }
        ("POST", "/api/delete-account") => {
            let email = get_string(body, "user").trim().to_lowercase();
            if email.is_empty() {
                error_reply(400, "Missing user")
            } else if accounts.remove(&email).is_none() {
                error_reply(404, "Account not found")
            } else {
                save_accounts(state, &accounts)?;
                let history = read_json(&history_path(state), json!([]))?;
                let history = history
                    .as_array()
                    .ok_or("IDLR history data is not a valid list.")?
                    .iter()
                    .filter(|item| get_string(item, "user") != email)
                    .cloned()
                    .collect::<Vec<_>>();
                write_json(&history_path(state), &json!(history))?;
                api_reply(200, json!({"ok": true}))
            }
        }
        _ => return Ok(None),
    };
    Ok(Some(reply))
}

fn history_request(
    state: &AppState,
    method: &str,
    url: &str,
    route: &str,
    body: &Value,
) -> Result<Option<ApiResponse>, String> {
    if !route.starts_with("/api/history") {
        return Ok(None);
    }
    let mut history = read_json(&history_path(state), json!([]))?
        .as_array()
        .cloned()
        .ok_or("IDLR history data is not a valid list.")?;
    let user = if method == "GET" || route.ends_with("/clear") || route.ends_with("/empty-trash") {
        query_value(url, "user")
    } else {
        get_string(body, "user").to_string()
    };
    let url_value = get_string(body, "url");
    let reply = match (method, route) {
        ("GET", "/api/history") => {
            let items = history
                .iter()
                .filter(|item| get_string(item, "user") == user)
                .rev()
                .take(120)
                .cloned()
                .collect::<Vec<_>>();
            api_reply(200, json!(items.into_iter().rev().collect::<Vec<_>>()))
        }
        ("DELETE", "/api/history/clear") => {
            for entry in &mut history {
                if get_string(entry, "user") == user {
                    entry["trashed"] = json!(true);
                }
            }
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true}))
        }
        ("DELETE", "/api/history/remove") => {
            for entry in &mut history {
                if get_string(entry, "user") == user && get_string(entry, "url") == url_value {
                    entry["trashed"] = json!(true);
                }
            }
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true}))
        }
        ("POST", "/api/history/delete") => {
            history.retain(|entry| {
                get_string(entry, "user") != user || get_string(entry, "url") != url_value
            });
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true}))
        }
        ("POST", "/api/history/restore") => {
            for entry in &mut history {
                if get_string(entry, "user") == user && get_string(entry, "url") == url_value {
                    entry["trashed"] = json!(false);
                }
            }
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true}))
        }
        ("DELETE", "/api/history/empty-trash") => {
            history.retain(|entry| {
                get_string(entry, "user") != user
                    || !entry
                        .get("trashed")
                        .and_then(Value::as_bool)
                        .unwrap_or(false)
            });
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true}))
        }
        ("POST", "/api/history/star") => {
            let mut starred = false;
            for entry in &mut history {
                if get_string(entry, "user") == user && get_string(entry, "url") == url_value {
                    starred = !entry
                        .get("starred")
                        .and_then(Value::as_bool)
                        .unwrap_or(false);
                    entry["starred"] = json!(starred);
                }
            }
            write_json(&history_path(state), &json!(history))?;
            api_reply(200, json!({"ok": true, "starred": starred}))
        }
        ("POST", "/api/history/rename") => {
            let title = body
                .get("newTitle")
                .or_else(|| body.get("new_title"))
                .and_then(Value::as_str)
                .unwrap_or_default()
                .trim()
                .chars()
                .take(120)
                .collect::<String>();
            if user.is_empty() || url_value.is_empty() {
                error_reply(400, "Missing user or url")
            } else if title.is_empty() {
                error_reply(400, "Title cannot be empty")
            } else if let Some(entry) = history.iter_mut().find(|entry| {
                get_string(entry, "user") == user && get_string(entry, "url") == url_value
            }) {
                entry["title"] = json!(title);
                write_json(&history_path(state), &json!(history))?;
                api_reply(200, json!({"ok": true}))
            } else {
                error_reply(404, "Entry not found")
            }
        }
        _ => return Ok(None),
    };
    Ok(Some(reply))
}

fn open_reveal_target(target: &RevealTarget) -> std::io::Result<()> {
    let (path, select) = match target {
        RevealTarget::File(path) => (path.as_path(), true),
        RevealTarget::Folder(path) => (path.as_path(), false),
    };

    #[cfg(target_os = "windows")]
    let mut command = {
        let mut command = Command::new("explorer.exe");
        if select {
            command.arg(format!("/select,{}", path.display()));
        } else {
            command.arg(path);
        }
        command
    };
    #[cfg(target_os = "macos")]
    let mut command = {
        let mut command = Command::new("open");
        if select {
            command.arg("-R").arg(path);
        } else {
            command.arg(path);
        }
        command
    };
    #[cfg(all(unix, not(target_os = "macos")))]
    let mut command = {
        let mut command = Command::new("xdg-open");
        // Linux desktop environments do not share a portable select-file API;
        // opening the containing directory is the reliable equivalent.
        let folder = if select {
            path.parent().unwrap_or_else(|| Path::new("/"))
        } else {
            path
        };
        command.arg(folder);
        command
    };

    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    command.spawn().map(|_| ())
}

fn reveal_request(
    state: &AppState,
    method: &str,
    _url: &str,
    route: &str,
    body: &Value,
) -> Result<Option<ApiResponse>, String> {
    if route != "/api/reveal" {
        return Ok(None);
    }
    if method != "POST" {
        return Ok(Some(error_reply(405, "Opening files requires a POST request.")));
    }

    let accounts = read_accounts(state)?;
    let history = read_json(&history_path(state), json!([]))?;
    let history = history
        .as_array()
        .ok_or("IDLR history data is not a valid list.")?;
    let target = match resolve_reveal_target(
        get_string(body, "user"),
        get_string(body, "url"),
        get_string(body, "folder"),
        &accounts,
        history,
    ) {
        Ok(target) => target,
        Err((status, message)) => return Ok(Some(error_reply(status, message))),
    };

    let (kind, path) = match &target {
        RevealTarget::File(path) => ("file", path),
        RevealTarget::Folder(path) => ("folder", path),
    };
    if let Err(error) = open_reveal_target(&target) {
        log::warn!("Could not open the download in the file manager: {error}");
        return Ok(Some(error_reply(
            500,
            "Your file manager refused to open that folder.",
        )));
    }
    Ok(Some(api_reply(
        200,
        json!({"ok": true, "kind": kind, "path": path.to_string_lossy()}),
    )))
}

/// Async + spawn_blocking: a synchronous Tauri command runs on the main
/// thread, so waiting on the worker mutex / a slow helper froze the whole
/// window at launch ("(Not Responding)"). The blocking conversation now
/// happens on a worker thread; the window keeps painting and answering.
#[tauri::command]
async fn api_request(
    state: State<'_, AppState>,
    method: String,
    url: String,
    body: Option<Value>,
) -> Result<ApiResponse, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        api_request_for_state(&state, &method, &url, body.unwrap_or(Value::Null))
    })
    .await
    .map_err(|error| format!("IDLR's request handler stopped: {error}"))?
}

/// Version/basics the shell knows without asking the helper. `partial`
/// tells the page the engine fields are still warming up, so it re-reads
/// once instead of painting "vundefined" or a false missing-FFmpeg badge.
fn native_info(state: &AppState) -> ApiResponse {
    if let Ok(cache) = state.info_cache.lock() {
        if let Some(body) = cache.as_ref() {
            return api_reply(200, body.clone());
        }
    }
    let network = state
        .browser_url
        .lock()
        .ok()
        .and_then(|url| url.clone())
        .map(Value::String)
        .unwrap_or(Value::Null);
    api_reply(
        200,
        json!({
            "version": APP_VERSION,
            "network": network,
            "frozen": true,
            "portable": is_portable(),
            "platform": std::env::consts::OS,
            "data_dir": state.data_dir.to_string_lossy(),
            "partial": true,
            "worker_ready": false,
            "problems": [],
        }),
    )
}

fn api_request_for_state(
    state: &AppState,
    method: &str,
    url: &str,
    body: Value,
) -> Result<ApiResponse, String> {
    let method = method.to_uppercase();
    let route = request_path(url);

    if method == "POST" && route == "/api/validate-save-path" {
        return Ok(validate_save_path(get_string(&body, "path")));
    }
    if let Some(response) = account_request(state, &method, url, route, &body)? {
        return Ok(response);
    }
    if let Some(response) = history_request(state, &method, url, route, &body)? {
        return Ok(response);
    }
    if let Some(response) = reveal_request(state, &method, url, route, &body)? {
        return Ok(response);
    }

    // /api/info at load must not queue behind the warmup on the worker
    // lock: answer natively until the warmup has cached the full body.
    // A caller that explicitly wants fresh engine data passes ?fresh=1
    // (Settings/Info re-reads), which still goes to the worker — off the
    // main thread now, with a hard timeout.
    if method == "GET" && route == "/api/info" && !url.contains("fresh=1") {
        return Ok(native_info(state));
    }
    let worker_route = route == "/api/download"
        || route == "/api/preview"
        || route == "/api/thumbnail"
        || route == "/api/info"
        || route == "/api/update-ytdlp"
        || route.starts_with("/api/progress-state/");
    if !worker_route {
        return Ok(error_reply(404, "Unknown IDLR command."));
    }
    let response = {
        let mut slot = state
            .worker
            .lock()
            .map_err(|_| "IDLR's download worker lock was poisoned.".to_string())?;
        match slot.request(&state.app, &method, &url, Some(body), worker_timeout(route)) {
            Ok(response) => response,
            // A 503 the page can render beats a rejected promise the UI swallows.
            Err(error) => api_reply(
                503,
                json!({
                    "error": "IDLR's download helper is not running, so downloads are paused. Restarting it usually fixes this — try again in a moment.",
                    "detail": error,
                    "code": "worker_unavailable",
                    "guidance": WORKER_GUIDANCE
                }),
            ),
        }
    };
    let mut response = response;
    if route == "/api/info" && response.status == 200 {
        response.body["version"] = json!(APP_VERSION);
        response.body["network"] = state
            .browser_url
            .lock()
            .map_err(|_| "IDLR's browser URL lock was poisoned.".to_string())?
            .as_ref()
            .map(|url| json!(url))
            .unwrap_or(Value::Null);
        response.body["frozen"] = json!(true);
        response.body["worker_ready"] = json!(true);
        if let Ok(mut cache) = state.info_cache.lock() {
            *cache = Some(response.body.clone());
        }
    }
    Ok(response)
}

#[tauri::command]
fn open_browser_view(state: State<'_, AppState>) -> Result<(), String> {
    let url = state
        .browser_url
        .lock()
        .map_err(|_| "IDLR's browser URL lock was poisoned.".to_string())?
        .clone()
        .ok_or_else(|| "The IDLR web view is not available right now.".to_string())?;
    open_browser(&url).map_err(|error| format!("Could not open the IDLR web view: {error}"))
}

#[tauri::command]
async fn select_folder(current_path: String) -> Option<String> {
    // The native picker blocks until the user answers; keep that wait off
    // the main thread so the window never looks hung behind the dialog.
    tauri::async_runtime::spawn_blocking(move || {
        let mut dialog = rfd::FileDialog::new();
        let current = expand_save_path(&current_path);
        if current.is_dir() {
            dialog = dialog.set_directory(current);
        }
        dialog
            .pick_folder()
            .map(|path| path.to_string_lossy().into_owned())
    })
    .await
    .ok()
    .flatten()
}

async fn check_app_update_for_app(app: &AppHandle) -> Result<AppUpdateStatus, String> {
    let current_version = app.package_info().version.to_string();
    let update = app
        .updater()
        .map_err(|error| format!("Could not configure the IDLR updater: {error}"))?
        .check()
        .await
        .map_err(|error| format!("Could not check for IDLR updates: {error}"))?;

    Ok(match update {
        Some(update) => AppUpdateStatus {
            available: true,
            current_version,
            version: Some(update.version),
            notes: update.body,
        },
        None => AppUpdateStatus {
            available: false,
            current_version,
            version: None,
            notes: None,
        },
    })
}

async fn install_app_update_for_app(app: &AppHandle) -> Result<String, String> {
    if is_portable() {
        // The signed updater installs the NSIS build; letting it run here
        // would silently turn a portable copy into an installed one and
        // strand the portable folder. Portable updates are manual, honestly.
        return Err(
            "This is the portable build, so updates are manual: download the new              IDLR-App-Portable.zip from the IDLR releases page and replace this              folder (keep your IDLR-Data folder)."
                .to_string(),
        );
    }
    let update = app
        .updater()
        .map_err(|error| format!("Could not configure the IDLR updater: {error}"))?
        .check()
        .await
        .map_err(|error| format!("Could not check for IDLR updates: {error}"))?
        .ok_or_else(|| "IDLR is already up to date.".to_string())?;
    let version = update.version.clone();

    update
        .download_and_install(|_, _| {}, || {})
        .await
        .map_err(|error| format!("Could not install IDLR {version}: {error}"))?;

    #[cfg(not(target_os = "windows"))]
    {
        let executable =
            std::env::current_exe().map_err(|error| format!("Could not locate IDLR: {error}"))?;
        let app = app.clone();
        thread::Builder::new()
            .name("idlr-update-restart".into())
            .spawn(move || {
                thread::sleep(Duration::from_secs(2));
                if let Err(error) = Command::new(executable).spawn() {
                    log::error!("IDLR was updated but could not restart automatically: {error}");
                    return;
                }
                app.exit(0);
            })
            .map_err(|error| {
                format!("IDLR was updated but could not restart automatically: {error}")
            })?;
    }

    Ok(version)
}

async fn app_update_api(app: &AppHandle, method: &str, body: Value) -> Result<ApiResponse, String> {
    if method != "POST" {
        return Ok(error_reply(405, "App updates require a POST request."));
    }

    match get_string(&body, "action") {
        "check" => {
            let status = check_app_update_for_app(app).await?;
            Ok(api_reply(200, json!(status)))
        }
        "install" => {
            let version = install_app_update_for_app(app).await?;
            Ok(api_reply(200, json!({"ok": true, "version": version})))
        }
        _ => Ok(error_reply(
            400,
            "Choose either the check or install update action.",
        )),
    }
}

#[tauri::command]
async fn check_app_update(app: AppHandle) -> Result<AppUpdateStatus, String> {
    check_app_update_for_app(&app).await
}

#[tauri::command]
async fn install_app_update(app: AppHandle) -> Result<String, String> {
    install_app_update_for_app(&app).await
}

/// Health of the media worker, so the UI can explain a problem instead of
/// letting downloads fail with a spinner that never moves.
#[tauri::command]
async fn worker_status(state: State<'_, AppState>) -> Result<WorkerStatus, String> {
    // Never queue behind a busy helper just to ask how it is: if the lock
    // is held, a request is in flight, which means the helper is running.
    match state.worker.try_lock() {
        Ok(mut slot) => Ok(slot.status()),
        Err(std::sync::TryLockError::WouldBlock) => Ok(WorkerStatus {
            ok: true,
            problem: None,
            restarts: 0,
            guidance: None,
        }),
        Err(std::sync::TryLockError::Poisoned(_)) => {
            Err("IDLR's download worker lock was poisoned.".to_string())
        }
    }
}

/// Start the media worker again on demand (the "Try again" button).
#[tauri::command]
async fn retry_worker(state: State<'_, AppState>) -> Result<WorkerStatus, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let app = state.app.clone();
        let mut slot = state
            .worker
            .lock()
            .map_err(|_| "IDLR's download worker lock was poisoned.".to_string())?;
        slot.worker = None;
        match Worker::start(&app) {
            Ok(worker) => {
                slot.worker = Some(worker);
                slot.problem = None;
                slot.restarts += 1;
                log::info!("IDLR's media worker was restarted.");
            }
            Err(error) => {
                slot.problem = Some(error);
            }
        }
        // The cached info described the old helper; drop it so the next
        // /api/info is honest about the new one warming up.
        if let Ok(mut cache) = state.info_cache.lock() {
            *cache = None;
        }
        Ok(slot.status())
    })
    .await
    .map_err(|error| format!("IDLR's request handler stopped: {error}"))?
}

pub fn run() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_log::Builder::default()
                .level(log::LevelFilter::Info)
                .build(),
        )
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| {
            let data_dir = app_data_dir().map_err(std::io::Error::other)?;
            let handle = app.handle().clone();
            // Never fail the whole app because the helper could not start; keep
            // the window available to explain the problem.
            let worker = WorkerSlot::start(&handle);
            let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(std::io::Error::other)?;
            let port = listener.local_addr().map_err(std::io::Error::other)?.port();
            let browser_url = format!("http://127.0.0.1:{port}");
            let assets = browser_assets_dir(&handle).map_err(std::io::Error::other)?;
            if !assets.join("index.html").is_file() {
                return Err(std::io::Error::other(format!(
                    "IDLR's browser interface is missing: {}",
                    assets.display()
                ))
                .into());
            }
            app.manage(AppState {
                data_dir,
                worker: Arc::new(Mutex::new(worker)),
                browser_url: Arc::new(Mutex::new(Some(browser_url.clone()))),
                info_cache: Arc::new(Mutex::new(None)),
                app: handle.clone(),
            });
            let app_handle = handle.clone();
            thread::Builder::new()
                .name("idlr-browser-server".into())
                .spawn(move || browser_server(app_handle, listener, assets, port))
                .map_err(std::io::Error::other)?;
            // The responsive browser view is an opt-in companion. Keep its
            // loopback service ready for the Settings button, but never launch a
            // second window behind the native app on startup.
            //
            // Warm the media worker while the window paints. The packaged helper
            // is a self-extracting binary whose first answer costs seconds; taking
            // that wait here means the user's first download or Settings visit
            // meets a helper that is already talking, instead of paying the whole
            // unpack on the click. A failure is only logged — the health banner
            // already knows how to explain a helper that is not running.
            let warm_handle = handle.clone();
            if let Err(error) = thread::Builder::new()
                .name("idlr-worker-warmup".into())
                .spawn(move || {
                    let state = warm_handle.state::<AppState>();
                    match api_request_for_state(&state, "GET", "/api/info?fresh=1", Value::Null) {
                        Ok(response) if response.status == 200 => {
                            log::info!("IDLR's media worker is warm.")
                        }
                        Ok(response) => log::warn!(
                            "IDLR's media worker answered the warmup with status {}.",
                            response.status
                        ),
                        Err(error) => {
                            log::warn!("IDLR's media worker warmup failed: {error}")
                        }
                    }
                })
            {
                log::warn!("Could not start IDLR's worker warmup: {error}");
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            api_request,
            open_browser_view,
            select_folder,
            check_app_update,
            install_app_update,
            worker_status,
            retry_worker
        ])
        .run(tauri::generate_context!())
        .expect("error while building tauri application");
}

#[cfg(test)]
mod tests {
    use super::{
        RevealTarget, TEMP_FILE_SEQUENCE, WorkerWait, browser_request_allowed,
        normalized_reveal_path, read_http_request, read_json, resolve_reveal_target,
        reveal_path_is_within, wait_for_line, worker_timeout, write_json,
    };
    use std::{sync::mpsc, time::Duration};
    use serde_json::json;
    use std::{
        fs,
        io::Write,
        net::{Shutdown, TcpListener, TcpStream},
        path::PathBuf,
        sync::atomic::Ordering,
        thread,
    };

    #[test]
    fn write_json_replaces_existing_data_without_leaving_temp_files() {
        let test_dir = PathBuf::from(std::env::temp_dir()).join(format!(
            "idlr-json-write-{}-{}",
            std::process::id(),
            TEMP_FILE_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&test_dir).expect("create test directory");
        let path = test_dir.join("accounts.json");

        write_json(&path, &json!({"account": "old"})).expect("write initial JSON");
        write_json(&path, &json!({"account": "new"})).expect("replace JSON");
        let actual = read_json(&path, json!(null)).expect("read replaced JSON");
        assert_eq!(actual, json!({"account": "new"}));
        assert_eq!(
            fs::read_dir(&test_dir)
                .expect("list test directory")
                .count(),
            1
        );

        fs::remove_dir_all(test_dir).expect("remove test directory");
    }

    #[test]
    fn reveal_uses_the_recorded_file_and_keeps_it_inside_its_download_folder() {
        let test_dir = std::env::temp_dir().join(format!(
            "idlr-reveal-{}-{}",
            std::process::id(),
            TEMP_FILE_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        let downloads = test_dir.join("Downloads");
        let outside = test_dir.join("Downloads backup");
        fs::create_dir_all(&downloads).expect("create download folder");
        fs::create_dir_all(&outside).expect("create adjacent folder");
        let file = downloads.join("movie.mp4");
        let unrelated = outside.join("other.mp4");
        fs::write(&file, b"movie").expect("write movie file");
        fs::write(&unrelated, b"other").expect("write unrelated file");

        assert!(reveal_path_is_within(&file, &downloads));
        assert!(!reveal_path_is_within(&unrelated, &downloads));

        let history = vec![json!({
            "user": "user@example.com",
            "url": "https://source.example/movie",
            "folder": downloads.to_string_lossy(),
            "file": file.to_string_lossy(),
        })];
        let accounts = serde_json::Map::new();
        let target = resolve_reveal_target(
            "USER@example.com",
            "https://source.example/movie",
            "",
            &accounts,
            &history,
        )
        .expect("resolve a recorded download");
        assert_eq!(target, RevealTarget::File(normalized_reveal_path(&file)));

        fs::remove_dir_all(test_dir).expect("remove reveal test directory");
    }

    #[test]
    fn reveal_rejects_an_arbitrary_folder_and_accepts_the_saved_folder_alias() {
        let test_dir = std::env::temp_dir().join(format!(
            "idlr-reveal-folder-{}-{}",
            std::process::id(),
            TEMP_FILE_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        let music = test_dir.join("Music");
        let secret = test_dir.join("Secret");
        fs::create_dir_all(&music).expect("create saved folder");
        fs::create_dir_all(&secret).expect("create unrelated folder");
        let accounts = json!({
            "user@example.com": {"prefs": {"savepath": music.to_string_lossy()}}
        })
        .as_object()
        .cloned()
        .expect("account map");

        let alias = test_dir.join("Music").join("..").join("Music");
        let target = resolve_reveal_target(
            "user@example.com",
            "",
            alias.to_string_lossy().as_ref(),
            &accounts,
            &[],
        )
        .expect("resolve the saved folder alias");
        assert_eq!(target, RevealTarget::Folder(normalized_reveal_path(&music)));

        let denied = resolve_reveal_target(
            "user@example.com",
            "",
            secret.to_string_lossy().as_ref(),
            &accounts,
            &[],
        )
        .expect_err("an unknown folder must not be opened");
        assert_eq!(denied.0, 404);

        fs::remove_dir_all(test_dir).expect("remove reveal test directory");
    }

    #[test]
    fn browser_bridge_accepts_only_its_local_origin() {
        let allowed = vec![
            ("Host".into(), "127.0.0.1:43210".into()),
            ("Origin".into(), "http://127.0.0.1:43210".into()),
            ("Sec-Fetch-Site".into(), "same-origin".into()),
        ];
        assert!(browser_request_allowed(&allowed, 43210));

        let cross_site = vec![
            ("Host".into(), "127.0.0.1:43210".into()),
            ("Origin".into(), "https://example.com".into()),
            ("Sec-Fetch-Site".into(), "cross-site".into()),
        ];
        assert!(!browser_request_allowed(&cross_site, 43210));

        let invalid_host = vec![("Host".into(), "example.com".into())];
        assert!(!browser_request_allowed(&invalid_host, 43210));
    }

    #[test]
    fn worker_wait_times_out_instead_of_blocking_forever() {
        // Regression: a silent helper (still self-extracting) used to block
        // the main thread in read_line with no timeout -> "(Not Responding)".
        let (_tx, rx) = mpsc::channel::<String>();
        let started = std::time::Instant::now();
        assert!(matches!(
            wait_for_line(&rx, Duration::from_millis(60)),
            Err(WorkerWait::Timeout)
        ));
        assert!(started.elapsed() < Duration::from_secs(2));
    }

    #[test]
    fn worker_wait_returns_the_line_and_reports_disconnect() {
        let (tx, rx) = mpsc::channel::<String>();
        tx.send("{\"id\":\"1\"}\n".into()).expect("send line");
        assert_eq!(
            wait_for_line(&rx, Duration::from_secs(1)).ok().as_deref(),
            Some("{\"id\":\"1\"}\n")
        );
        drop(tx);
        assert!(matches!(
            wait_for_line(&rx, Duration::from_secs(1)),
            Err(WorkerWait::Disconnected)
        ));
    }

    #[test]
    fn every_worker_route_has_a_finite_timeout() {
        for route in [
            "/api/info",
            "/api/preview",
            "/api/thumbnail",
            "/api/download",
            "/api/update-ytdlp",
            "/api/progress-state/abc",
            "/api/anything-else",
        ] {
            let timeout = worker_timeout(route);
            assert!(timeout > Duration::ZERO && timeout <= Duration::from_secs(600));
        }
        assert!(worker_timeout("/api/progress-state/abc") < worker_timeout("/api/preview"));
    }

    #[test]
    fn browser_bridge_parses_json_requests() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).expect("bind test listener");
        let address = listener.local_addr().expect("get test address");
        let client = thread::spawn(move || {
            let mut stream = TcpStream::connect(address).expect("connect test client");
            stream
                .write_all(
                    b"POST /api/login HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 15\r\n\r\n{\"ok\":true}    ",
                )
                .expect("write test request");
            stream.shutdown(Shutdown::Write).expect("finish request");
        });
        let (mut stream, _) = listener.accept().expect("accept test request");
        let request = read_http_request(&mut stream).expect("parse request");
        client.join().expect("finish test client");

        assert_eq!(request.0, "POST");
        assert_eq!(request.1, "/api/login");
        assert_eq!(
            serde_json::from_slice::<serde_json::Value>(&request.3).expect("parse JSON body"),
            json!({"ok": true})
        );
    }
}
