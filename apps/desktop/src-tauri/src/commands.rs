use serde::{Deserialize, Serialize};
use std::process::{Command, Stdio, Child};
use std::io::{BufRead, BufReader};
use std::sync::Mutex;
use once_cell::sync::Lazy;

/// Global sidecar manager — one persistent Python process per app instance.
/// Replaces the old subprocess-per-call pattern (which had 10-14s model load tax).
static SIDECAR: Lazy<Mutex<Option<Sidecar>>> = Lazy::new(|| Mutex::new(None));

struct Sidecar {
    child: Child,
    base_url: String,
    /// Per-launch bearer token. Lives only in this process's memory and in the
    /// sidecar's environment — never written to disk, never sent to the webview.
    token: String,
}

/// 256 bits from the OS CSPRNG, hex-encoded.
fn generate_token() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::getrandom(&mut bytes).map_err(|e| format!("could not generate API token: {}", e))?;
    Ok(bytes.iter().map(|b| format!("{:02x}", b)).collect())
}

/// The running sidecar's token (every request except /api/health needs it).
pub(crate) fn current_token() -> Result<String, String> {
    let guard = SIDECAR.lock().map_err(|e| e.to_string())?;
    guard
        .as_ref()
        .map(|s| s.token.clone())
        .ok_or_else(|| "sidecar is not running".to_string())
}

/// The running sidecar's address, or `None` — unlike `get_sidecar` this never starts one.
pub(crate) fn running_base() -> Option<String> {
    SIDECAR.lock().ok()?.as_ref().map(|s| s.base_url.clone())
}

/// Find a free TCP port on localhost.
fn find_free_port() -> Result<u16, String> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("failed to bind socket: {}", e))?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    drop(listener);
    Ok(port)
}

/// How to start the sidecar: a program, its leading arguments, and where to run it (if anywhere).
#[derive(Debug, PartialEq)]
struct Launch {
    program: std::path::PathBuf,
    args: Vec<String>,
    dir: Option<std::path::PathBuf>,
}

/// The frozen sidecar a packaged app ships: `<App>.app/Contents/Resources/sidecar/dumbo-sidecar`
/// (the executable sits next to its `_internal/` folder, so it has to stay inside this directory).
/// `exe` is the app's own executable, `<App>.app/Contents/MacOS/<name>`.
fn bundled_sidecar(exe: &std::path::Path) -> Option<std::path::PathBuf> {
    let candidate = exe.parent()?.parent()?.join("Resources/sidecar/dumbo-sidecar");
    candidate.is_file().then_some(candidate)
}

/// Decide how to start the sidecar. In order:
///   1. `$DUMBO_PYTHON` — a developer's explicit choice: `<python> -m dumbo.sidecar`.
///   2. The sidecar shipped inside this app — the only one that exists on someone else's machine.
///   3. `<module_dir>/.venv/bin/python` — running from a source checkout.
///   4. `python3` on the PATH.
/// `module_dir` is a path baked in when this was *compiled*: it means nothing inside an installed app,
/// which is why (2) never uses it as a working directory.
fn plan_launch(
    dumbo_python: Option<String>,
    exe: Option<&std::path::Path>,
    module_dir: &str,
) -> Launch {
    let module = |python: std::path::PathBuf| Launch {
        program: python,
        args: vec!["-m".into(), "dumbo.sidecar".into()],
        dir: Some(std::path::PathBuf::from(module_dir)),
    };
    if let Some(python) = dumbo_python {
        return module(python.into());
    }
    if let Some(bundled) = exe.and_then(bundled_sidecar) {
        return Launch { program: bundled, args: vec![], dir: None };
    }
    let venv = std::path::Path::new(module_dir).join(".venv/bin/python");
    module(if venv.exists() { venv } else { "python3".into() })
}

/// Start the dumbo-core sidecar as a persistent HTTP server.
fn start_sidecar() -> Result<Sidecar, String> {
    let port = find_free_port()?;
    let token = generate_token()?;

    // Path to the dumbo-core source checkout (development only — see `plan_launch`).
    let module_dir = std::env::var("DUMBO_MODULE_DIR")
        .unwrap_or_else(|_| concat!(env!("CARGO_MANIFEST_DIR"), "/../../../packages/core").to_string());
    let exe = std::env::current_exe().ok();
    let launch = plan_launch(std::env::var("DUMBO_PYTHON").ok(), exe.as_deref(), &module_dir);

    // Start the sidecar HTTP server.
    let mut cmd = Command::new(&launch.program);
    if let Some(dir) = &launch.dir {
        cmd.current_dir(dir);
    }
    let mut child = cmd
        .args(&launch.args)
        .arg("--port")
        .arg(port.to_string())
        .arg("--parent-pid")
        .arg(std::process::id().to_string())
        .env("DUMBO_API_TOKEN", &token)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("failed to spawn sidecar {}: {}", launch.program.display(), e))?;

    // Read stdout/stderr in background threads to prevent pipe deadlock.
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let _stdout_thread = std::thread::spawn(move || {
        let reader = BufReader::new(stdout);
        for line in reader.lines() {
            if let Ok(l) = line {
                eprintln!("[sidecar] {}", l);
            }
        }
    });

    let stderr = child.stderr.take().ok_or("no stderr")?;
    let _stderr_thread = std::thread::spawn(move || {
        let reader = BufReader::new(stderr);
        for line in reader.lines() {
            if let Ok(l) = line {
                eprintln!("[sidecar] {}", l);
            }
        }
    });

    let base_url = format!("http://127.0.0.1:{}", port);

    // Wait for the sidecar to be ready (poll /health).
    let client = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(2))
        .build()
        .map_err(|e| e.to_string())?;

    let mut ready = false;
    for _ in 0..120 {
        // Give the process a moment to start.
        std::thread::sleep(std::time::Duration::from_millis(500));

        // Check if the process has exited.
        if child.try_wait().map_err(|e| e.to_string())?.is_some() {
            return Err("sidecar exited during startup".to_string());
        }

        match client.get(&format!("{}/api/health", base_url)).send() {
            Ok(resp) if resp.status().is_success() => {
                ready = true;
                break;
            }
            _ => {} // not ready yet
        }
    }

    if !ready {
        let _ = child.kill();
        return Err("sidecar did not become ready within 60s".to_string());
    }

    eprintln!("[dumbo] sidecar ready at {}", base_url);
    Ok(Sidecar { child, base_url, token })
}

/// Get or start the global sidecar.
pub(crate) fn get_sidecar() -> Result<String, String> {
    let mut guard = SIDECAR.lock().map_err(|e| e.to_string())?;
    if let Some(ref sidecar) = *guard {
        return Ok(sidecar.base_url.clone());
    }

    let sidecar = start_sidecar()?;
    let base_url = sidecar.base_url.clone();
    *guard = Some(sidecar);
    Ok(base_url)
}

#[derive(Debug, Serialize, Deserialize)]
pub struct DumboConfigResponse {
    provider: String,
    model_path: Option<String>,
    memory_db: String,
    emotions: bool,
    stt_provider: String,
    tts_provider: String,
    reference_voice: Option<String>,
    kokoro_voice: String,
}

#[derive(Debug, Deserialize)]
pub struct ChatInput {
    message: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ChatOutput {
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
}

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct EmotionState {
    valence: f64,
    arousal: f64,
    dominance: f64,
}

#[derive(Debug, Deserialize)]
pub struct SpeakInput {
    text: String,
    provider: Option<String>,
    voice: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SpeakOutput {
    audio_path: Option<String>,
    provider: String,
    duration_seconds: Option<f64>,
    fallback: bool,
}

#[derive(Debug, Deserialize)]
pub struct VoiceInput {
    audio: String,
    output: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct VoiceOutput {
    transcription: String,
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
    audio_path: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct AutonomousInput {
    goal: String,
    dry_run: Option<bool>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct AutonomousOutput {
    success: bool,
    steps_completed: Vec<String>,
    steps_failed: Vec<String>,
    summary: String,
    timestamp: String,
    error: Option<String>,
}

/// HTTP POST JSON to the sidecar and parse the response.
fn sidecar_post<T: serde::de::DeserializeOwned>(
    base_url: &str,
    path: &str,
    body: &serde_json::Value,
) -> Result<T, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(120))
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .post(&format!("{}{}", base_url, path))
        .bearer_auth(current_token()?)
        .json(body)
        .send()
        .map_err(|e| format!("sidecar request failed: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("sidecar returned HTTP {}", resp.status()));
    }

    resp.json::<T>()
        .map_err(|e| format!("failed to parse sidecar response: {}", e))
}

/// HTTP GET from the sidecar.
fn sidecar_get<T: serde::de::DeserializeOwned>(
    base_url: &str,
    path: &str,
) -> Result<T, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .get(&format!("{}{}", base_url, path))
        .bearer_auth(current_token()?)
        .send()
        .map_err(|e| format!("sidecar request failed: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("sidecar returned HTTP {}", resp.status()));
    }

    resp.json::<T>()
        .map_err(|e| format!("failed to parse sidecar response: {}", e))
}

/// Run blocking sidecar work (process spawn, HTTP) off the UI/async threads.
pub(crate) async fn blocking<T, F>(f: F) -> Result<T, String>
where
    F: FnOnce() -> Result<T, String> + Send + 'static,
    T: Send + 'static,
{
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn dumbo_config() -> Result<DumboConfigResponse, String> {
    blocking(|| {
        let base_url = get_sidecar()?;
        sidecar_get(&base_url, "/api/config")
    })
    .await
}

#[tauri::command]
pub async fn dumbo_chat(input: ChatInput) -> Result<ChatOutput, String> {
    blocking(move || {
        let base_url = get_sidecar()?;
        let body = serde_json::json!({ "message": input.message });
        sidecar_post(&base_url, "/api/chat", &body)
    })
    .await
}

#[tauri::command]
pub async fn dumbo_speak(input: SpeakInput) -> Result<SpeakOutput, String> {
    blocking(move || {
        let base_url = get_sidecar()?;
        let body = serde_json::json!({
            "text": input.text,
            "provider": input.provider,
            "voice": input.voice,
        });
        sidecar_post(&base_url, "/api/speak", &body)
    })
    .await
}

#[tauri::command]
pub async fn dumbo_voice(input: VoiceInput) -> Result<VoiceOutput, String> {
    blocking(move || {
        let base_url = get_sidecar()?;
        let body = serde_json::json!({
            "audio": input.audio,
            "output": input.output,
        });
        sidecar_post(&base_url, "/api/voice", &body)
    })
    .await
}

#[tauri::command]
pub async fn dumbo_autonomous(input: AutonomousInput) -> Result<AutonomousOutput, String> {
    blocking(move || {
        let base_url = get_sidecar()?;
        let body = serde_json::json!({
            "goal": input.goal,
            "dry_run": input.dry_run.unwrap_or(false),
        });
        sidecar_post(&base_url, "/api/autonomous", &body)
    })
    .await
}

// ── Voice (audio in/out as base64 so the webview never touches the filesystem) ──

#[derive(Debug, Deserialize)]
pub struct VoiceBytesInput {
    /// WAV (16-bit PCM mono) recorded in the webview, base64-encoded.
    pub audio_b64: String,
}

#[derive(Debug, Serialize)]
pub struct VoiceBytesOutput {
    transcription: String,
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
    /// Spoken reply (WAV, base64) when the core could synthesise one.
    audio_b64: Option<String>,
    error: Option<String>,
}

#[derive(Debug, Deserialize)]
struct VoiceRaw {
    transcription: String,
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
    #[allow(dead_code)]
    audio_path: Option<String>,
    error: Option<String>,
}

fn temp_wav(tag: &str) -> std::path::PathBuf {
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    std::env::temp_dir().join(format!("dumbo-{tag}-{stamp}.wav"))
}

#[tauri::command]
pub async fn dumbo_voice_b64(input: VoiceBytesInput) -> Result<VoiceBytesOutput, String> {
    use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
    blocking(move || {
        let bytes = B64.decode(input.audio_b64.as_bytes()).map_err(|e| format!("bad audio: {e}"))?;
        let (inp, out) = (temp_wav("in"), temp_wav("out"));
        std::fs::write(&inp, &bytes).map_err(|e| format!("could not save audio: {e}"))?;

        let base_url = get_sidecar()?;
        let body = serde_json::json!({
            "audio": inp.to_string_lossy(),
            "output": out.to_string_lossy(),
        });
        let res: Result<VoiceRaw, String> = sidecar_post(&base_url, "/api/voice", &body);
        let audio_b64 = std::fs::read(&out).ok().map(|b| B64.encode(b));
        let _ = std::fs::remove_file(&inp);
        let _ = std::fs::remove_file(&out);

        let v = res?;
        Ok(VoiceBytesOutput {
            transcription: v.transcription,
            response: v.response,
            emotion: v.emotion,
            memories_used: v.memories_used,
            fallback: v.fallback,
            audio_b64,
            error: v.error,
        })
    })
    .await
}

#[derive(Debug, Serialize)]
pub struct SpeakBytesOutput {
    audio_b64: Option<String>,
    provider: String,
}

#[tauri::command]
pub async fn dumbo_speak_b64(text: String) -> Result<SpeakBytesOutput, String> {
    use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
    blocking(move || {
        let out = temp_wav("tts");
        let base_url = get_sidecar()?;
        let body = serde_json::json!({ "text": text, "output": out.to_string_lossy() });
        let res: Result<SpeakOutput, String> = sidecar_post(&base_url, "/api/speak", &body);
        let audio_b64 = std::fs::read(&out).ok().map(|b| B64.encode(b));
        let _ = std::fs::remove_file(&out);
        let r = res?;
        Ok(SpeakBytesOutput { audio_b64, provider: r.provider })
    })
    .await
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ModelInfo {
    name: String,
    size_mb: u32,
    ram_min_gb: u32,
    license: String,
    note: String,
}

#[tauri::command]
pub async fn dumbo_models() -> Result<Vec<ModelInfo>, String> {
    blocking(|| {
        let base_url = get_sidecar()?;
        sidecar_get(&base_url, "/api/models")
    })
    .await
}

/// Kill the sidecar (also called automatically when the app exits).
pub fn shutdown_sidecar() {
    if let Ok(mut guard) = SIDECAR.lock() {
        if let Some(mut sidecar) = guard.take() {
            let _ = sidecar.child.kill();
            let _ = sidecar.child.wait();
        }
    }
}

#[tauri::command]
pub fn dumbo_shutdown() -> Result<(), String> {
    shutdown_sidecar();
    Ok(())
}

#[cfg(test)]
mod launch_tests {
    use super::*;
    use std::fs;
    use std::path::{Path, PathBuf};

    /// A throwaway directory that removes itself when the test ends (pass or fail).
    struct Scratch(PathBuf);
    impl std::ops::Deref for Scratch {
        type Target = Path;
        fn deref(&self) -> &Path {
            &self.0
        }
    }
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn scratch(tag: &str) -> Scratch {
        let d = std::env::temp_dir().join(format!("dumbo-launch-{}-{}", tag, std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        Scratch(d)
    }

    /// An installed app: `Dumbo.app/Contents/MacOS/dumbo` (+ the sidecar if asked). Returns the executable.
    fn installed_app(root: &Path, with_sidecar: bool) -> PathBuf {
        let macos = root.join("Dumbo.app/Contents/MacOS");
        fs::create_dir_all(&macos).unwrap();
        let exe = macos.join("dumbo");
        fs::write(&exe, b"").unwrap();
        if with_sidecar {
            let dir = root.join("Dumbo.app/Contents/Resources/sidecar");
            fs::create_dir_all(&dir).unwrap();
            fs::write(dir.join("dumbo-sidecar"), b"").unwrap();
        }
        exe
    }

    #[test]
    fn the_sidecar_shipped_inside_the_app_is_found() {
        let root = scratch("found");
        let exe = installed_app(&root, true);
        assert_eq!(
            bundled_sidecar(&exe),
            Some(root.join("Dumbo.app/Contents/Resources/sidecar/dumbo-sidecar"))
        );
    }

    #[test]
    fn an_app_without_a_sidecar_has_none() {
        let root = scratch("none");
        assert_eq!(bundled_sidecar(&installed_app(&root, false)), None);
    }

    #[test]
    fn a_folder_with_the_right_name_is_not_the_sidecar() {
        let root = scratch("dir");
        let exe = installed_app(&root, false);
        fs::create_dir_all(root.join("Dumbo.app/Contents/Resources/sidecar/dumbo-sidecar")).unwrap();
        assert_eq!(bundled_sidecar(&exe), None);
    }

    #[test]
    fn a_shipped_app_runs_its_own_sidecar_and_does_not_use_the_build_machines_folder() {
        let root = scratch("ship");
        let exe = installed_app(&root, true);
        let plan = plan_launch(None, Some(&exe), "/Users/someone/else/packages/core");
        assert_eq!(plan.program, root.join("Dumbo.app/Contents/Resources/sidecar/dumbo-sidecar"));
        assert!(plan.args.is_empty());
        assert_eq!(plan.dir, None); // a working directory that doesn't exist would make the spawn fail
    }

    #[test]
    fn a_developers_dumbo_python_beats_the_shipped_sidecar() {
        let root = scratch("dev");
        let exe = installed_app(&root, true);
        let plan = plan_launch(Some("/opt/py/bin/python".into()), Some(&exe), "/src/core");
        assert_eq!(plan.program, PathBuf::from("/opt/py/bin/python"));
        assert_eq!(plan.args, vec!["-m", "dumbo.sidecar"]);
        assert_eq!(plan.dir, Some(PathBuf::from("/src/core")));
    }

    #[test]
    fn a_source_checkout_uses_its_virtualenv() {
        let root = scratch("venv");
        let py = root.join(".venv/bin/python");
        fs::create_dir_all(py.parent().unwrap()).unwrap();
        fs::write(&py, b"").unwrap();
        let exe = installed_app(&root, false);
        let plan = plan_launch(None, Some(&exe), root.to_str().unwrap());
        assert_eq!(plan.program, py);
        assert_eq!(plan.args, vec!["-m", "dumbo.sidecar"]);
        assert_eq!(plan.dir, Some(root.to_path_buf()));
    }

    #[test]
    fn with_nothing_else_it_falls_back_to_the_python_on_the_path() {
        let plan = plan_launch(None, None, "/no/such/checkout");
        assert_eq!(plan.program, PathBuf::from("python3"));
        assert_eq!(plan.args, vec!["-m", "dumbo.sidecar"]);
    }
}
