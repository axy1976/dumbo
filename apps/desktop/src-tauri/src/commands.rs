use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::process::{Command, Stdio, Child};
use std::io::{BufRead, BufReader, Write};
use std::sync::Mutex;
use once_cell::sync::Lazy;
use tauri::AppHandle;

/// Global sidecar manager — one persistent Python process per app instance.
/// Replaces the old subprocess-per-call pattern (which had 10-14s model load tax).
static SIDECAR: Lazy<Mutex<Option<Sidecar>>> = Lazy::new(|| Mutex::new(None));

struct Sidecar {
    child: Child,
    port: u16,
    base_url: String,
}

/// Find a free TCP port on localhost.
fn find_free_port() -> Result<u16, String> {
    let listener = std::net::TcpListener::bind("127.0.0.1:0")
        .map_err(|e| format!("failed to bind socket: {}", e))?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    drop(listener);
    Ok(port)
}

/// Start the Python dumbo-core sidecar as a persistent HTTP server.
fn start_sidecar() -> Result<Sidecar, String> {
    let port = find_free_port()?;

    // Find the Python executable (venv or system).
    let python = std::env::var("DUMBO_PYTHON")
        .unwrap_or_else(|_| "python3".to_string());

    // Path to dumbo-core directory.
    let module_dir = std::env::var("DUMBO_MODULE_DIR")
        .unwrap_or_else(|_| "packages/core".to_string());

    // Start the Python sidecar HTTP server.
    let mut child = Command::new(&python)
        .current_dir(&module_dir)
        .arg("-m")
        .arg("dumbo.sidecar")
        .arg("--port")
        .arg(port.to_string())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("failed to spawn sidecar {}: {}", python, e))?;

    // Read stdout/stderr in background threads to prevent pipe deadlock.
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let _stdout_thread = std::thread::spawn(move || {
        let reader = BufReader::new(stdout);
        for line in reader.lines() {
            if let Ok(l) = line {
                tracing::debug!("[sidecar stdout] {}", l);
            }
        }
    });

    let stderr = child.stderr.take().ok_or("no stderr")?;
    let _stderr_thread = std::thread::spawn(move || {
        let reader = BufReader::new(stderr);
        for line in reader.lines() {
            if let Ok(l) = line {
                tracing::warn!("[sidecar stderr] {}", l);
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

        match client.get(&format!("{}/health", base_url)).send() {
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

    Ok(Sidecar { child, port, base_url })
}

/// Get or start the global sidecar.
fn get_sidecar() -> Result<String, String> {
    let mut guard = SIDECAR.lock().map_err(|e| e.to_string())?;
    if let Some(ref sidecar) = *guard {
        return Ok(sidecar.base_url.clone());
    }

    let sidecar = start_sidecar()?;
    let base_url = sidecar.base_url.clone();
    *guard = Some(sidecar);
    Ok(base_url)
}

#[derive(Debug, Serialize)]
struct DumboConfigResponse {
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
struct ChatInput {
    message: String,
}

#[derive(Debug, Serialize)]
struct ChatOutput {
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
}

#[derive(Debug, Serialize, Clone)]
struct EmotionState {
    valence: f64,
    arousal: f64,
    dominance: f64,
}

#[derive(Debug, Deserialize)]
struct SpeakInput {
    text: String,
    provider: Option<String>,
    voice: Option<String>,
}

#[derive(Debug, Serialize)]
struct SpeakOutput {
    audio_path: Option<String>,
    provider: String,
    duration_seconds: Option<f64>,
    fallback: bool,
}

#[derive(Debug, Deserialize)]
struct VoiceInput {
    audio: String,
    output: Option<String>,
}

#[derive(Debug, Serialize)]
struct VoiceOutput {
    transcription: String,
    response: String,
    emotion: EmotionState,
    memories_used: Vec<String>,
    fallback: bool,
    audio_path: Option<String>,
}

#[derive(Debug, Deserialize)]
struct AutonomousInput {
    goal: String,
    confirmed: Option<bool>,
    explicit_approval: Option<bool>,
    dry_run: Option<bool>,
}

#[derive(Debug, Serialize)]
struct AutonomousOutput {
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
        .send()
        .map_err(|e| format!("sidecar request failed: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("sidecar returned HTTP {}", resp.status()));
    }

    resp.json::<T>()
        .map_err(|e| format!("failed to parse sidecar response: {}", e))
}

#[tauri::command]
fn dumbo_config() -> Result<DumboConfigResponse, String> {
    let base_url = get_sidecar()?;
    let cfg: DumboConfigResponse = sidecar_get(&base_url, "/api/config")?;
    Ok(cfg)
}

#[tauri::command]
fn dumbo_chat(input: ChatInput) -> Result<ChatOutput, String> {
    let base_url = get_sidecar()?;
    let body = serde_json::json!({
        "message": input.message,
    });
    let out: ChatOutput = sidecar_post(&base_url, "/api/chat", &body)?;
    Ok(out)
}

#[tauri::command]
fn dumbo_speak(input: SpeakInput) -> Result<SpeakOutput, String> {
    let base_url = get_sidecar()?;
    let body = serde_json::json!({
        "text": input.text,
        "provider": input.provider,
        "voice": input.voice,
    });
    let out: SpeakOutput = sidecar_post(&base_url, "/api/speak", &body)?;
    Ok(out)
}

#[tauri::command]
fn dumbo_voice(input: VoiceInput) -> Result<VoiceOutput, String> {
    let base_url = get_sidecar()?;
    let body = serde_json::json!({
        "audio": input.audio,
        "output": input.output,
    });
    let out: VoiceOutput = sidecar_post(&base_url, "/api/voice", &body)?;
    Ok(out)
}

#[tauri::command]
fn dumbo_autonomous(input: AutonomousInput) -> Result<AutonomousOutput, String> {
    let base_url = get_sidecar()?;
    let body = serde_json::json!({
        "goal": input.goal,
        "confirmed": input.confirmed.unwrap_or(false),
        "explicit_approval": input.explicit_approval.unwrap_or(false),
        "dry_run": input.dry_run.unwrap_or(false),
    });
    let out: AutonomousOutput = sidecar_post(&base_url, "/api/autonomous", &body)?;
    Ok(out)
}

#[tauri::command]
fn dumbo_models() -> Result<Vec<ModelInfo>, String> {
    let base_url = get_sidecar()?;
    let out: Vec<ModelInfo> = sidecar_get(&base_url, "/api/models")?;
    Ok(out)
}

#[derive(Debug, Serialize)]
struct ModelInfo {
    name: String,
    size_mb: u32,
    ram_min_gb: u32,
    license: String,
    note: String,
}

/// Shutdown the sidecar when the app closes.
#[tauri::command]
fn dumbo_shutdown() -> Result<(), String> {
    let mut guard = SIDECAR.lock().map_err(|e| e.to_string())?;
    if let Some(mut sidecar) = guard.take() {
        let _ = sidecar.child.kill();
        let _ = sidecar.child.wait();
    }
    Ok(())
}
