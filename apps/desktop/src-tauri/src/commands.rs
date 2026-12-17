use serde::{Deserialize, Serialize};
use std::process::{Command, Stdio};
use std::io::{BufRead, BufReader, Write};

#[derive(Debug, Serialize)]
struct DumboConfigResponse {
    provider: String,
    model_path: Option<String>,
    memory_db: String,
    emotions: bool,
    stt_provider: String,
    tts_provider: String,
    reference_voice: Option<String>,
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
    audio_path: Option<String>,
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
}

#[derive(Debug, Serialize)]
struct SpeakOutput {
    audio_path: Option<String>,
    provider: String,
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

/// Find the dumbo-core Python executable.
/// Looks for a venv at packages/core/.venv relative to the app,
/// or falls back to system `python3`.
fn dumbo_python() -> String {
    // Check common locations relative to the executable
    let candidates = [
        "../../packages/core/.venv/bin/python",
        "../../packages/core/.venv/bin/python3",
        "../packages/core/.venv/bin/python",
        "../packages/core/.venv/bin/python3",
    ];
    for c in &candidates {
        if std::path::Path::new(c).exists() {
            return c.to_string();
        }
    }
    "python3".to_string()
}

/// Path to the dumbo module entry point.
fn dumbo_module_dir() -> String {
    let candidates = [
        "../../packages/core",
        "../packages/core",
        "packages/core",
    ];
    for c in &candidates {
        if std::path::Path::new(c).exists() {
            return c.to_string();
        }
    }
    "packages/core".to_string()
}

/// Run a Python module command and capture stdout as a String.
fn run_dumbo_python(args: &[&str]) -> Result<String, String> {
    let python = dumbo_python();
    let module_dir = dumbo_module_dir();

    let mut cmd = Command::new(&python);
    cmd.current_dir(&module_dir)
       .stdout(Stdio::piped())
       .stderr(Stdio::piped())
       .stdin(Stdio::piped());

    for a in args {
        cmd.arg(a);
    }

    let mut child = cmd.spawn().map_err(|e| format!("failed to spawn {}: {}", python, e))?;

    // Feed stdin if we have input (for chat pipe mode)
    // ... (left as stdio for future pipe-based input)

    let stdout = child.stdout.take().ok_or("no stdout")?;
    let reader = BufReader::new(stdout);
    let output: Result<String, _> = reader.lines().collect();

    let status = child.wait().map_err(|e| e.to_string())?;
    let out = output.map_err(|e| e.to_string())?;

    if status.success() {
        Ok(out.trim().to_string())
    } else {
        Err(format!("dumbo exited with status {}", status))
    }
}

#[tauri::command]
fn dumbo_config() -> Result<DumboConfigResponse, String> {
    // Read config by invoking the mock config command
    let out = run_dumbo_python(&["-m", "dumbo", "config"])?;
    // Parse simple key: value lines from CLI output
    let mut provider = "mock".to_string();
    let mut model_path: Option<String> = None;
    let mut memory_db = String::new();
    let mut emotions = false;
    let mut stt_provider = "mock".to_string();
    let mut tts_provider = "mock".to_string();
    let mut reference_voice: Option<String> = None;

    for line in out.lines() {
        if let Some(rest) = line.strip_prefix("LLM: ") {
            provider = rest.split_whitespace().next().unwrap_or("mock").to_string();
        } else if let Some(rest) = line.strip_prefix("Memory DB: ") {
            memory_db = rest.to_string();
        } else if let Some(rest) = line.strip_prefix("Emotions: ") {
            emotions = rest.trim() == "1" || rest.trim().to_lowercase() == "true";
        } else if let Some(rest) = line.strip_prefix("STT: ") {
            stt_provider = rest.to_string();
        } else if let Some(rest) = line.strip_prefix("TTS: ") {
            tts_provider = rest.to_string();
        } else if let Some(rest) = line.strip_prefix("Reference voice: ") {
            reference_voice = Some(rest.to_string());
        }
    }

    Ok(DumboConfigResponse {
        provider,
        model_path,
        memory_db,
        emotions,
        stt_provider,
        tts_provider,
        reference_voice,
    })
}

#[tauri::command]
fn dumbo_chat(input: ChatInput) -> Result<ChatOutput, String> {
    // For MVP, delegate to a local Python HTTP server or subprocess.
    // Here we spawn `python -m dumbo chat` non-interactively is not supported
    // by the CLI, so we instead call a small inline Python snippet.
    let python = dumbo_python();
    let module_dir = dumbo_module_dir();

    let script = format!(
        r#"
import json, sys
sys.path.insert(0, ".")
from dumbo.config import DumboConfig
from dumbo.agent import DumboAgent

cfg = DumboConfig()
cfg.llm.provider = "mock"
agent = DumboAgent(cfg)
result = agent.chat({msg:!r})
print(json.dumps({{
    "response": result.response,
    "emotion": {{
        "valence": result.emotion.valence,
        "arousal": result.emotion.arousal,
        "dominance": result.emotion.dominance,
    }},
    "memories_used": result.memories_used,
    "fallback": result.fallback,
}}))
agent.close()
"#,
        msg = input.message
    );

    let mut cmd = Command::new(&python);
    cmd.current_dir(&module_dir)
       .arg("-c")
       .arg(&script)
       .stdout(Stdio::piped())
       .stderr(Stdio::piped());

    let mut child = cmd.spawn().map_err(|e| format!("spawn error: {}", e))?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let reader = BufReader::new(stdout);
    let output: Result<String, _> = reader.lines().collect();
    let status = child.wait().map_err(|e| e.to_string())?;
    let out = output.map_err(|e| e.to_string())?;

    if !status.success() {
        let stderr: String = child.stderr.take().ok_or("no stderr")?;
        let _ = BufReader::new(stderr.as_bytes()).lines().collect::<Result<Vec<_>, _>>();
        return Err(format!("dumbo chat failed: {}", out));
    }

    let parsed: ChatOutput = serde_json::from_str(out.trim())
        .map_err(|e| format!("json parse error: {}", e))?;
    Ok(parsed)
}

#[tauri::command]
fn dumbo_speak(input: SpeakInput) -> Result<SpeakOutput, String> {
    let python = dumbo_python();
    let module_dir = dumbo_module_dir();

    let script = format!(
        r#"
import json, sys
sys.path.insert(0, ".")
from dumbo.tts import create_tts

provider = {provider:!r}
tts = create_tts(provider)
result = tts.synthesize({text:!r}, "/tmp/dumbo_spoke.wav")
print(json.dumps({{
    "audio_path": result.audio_path,
    "provider": result.provider,
    "fallback": result.fallback,
}}))
"#,
        provider = input.provider.unwrap_or_else(|| "mock".to_string()),
        text = input.text
    );

    let mut cmd = Command::new(&python);
    cmd.current_dir(&module_dir)
       .arg("-c")
       .arg(&script)
       .stdout(Stdio::piped())
       .stderr(Stdio::piped());

    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let reader = BufReader::new(stdout);
    let output: Result<String, _> = reader.lines().collect();
    let status = child.wait().map_err(|e| e.to_string())?;
    let out = output.map_err(|e| e.to_string())?;

    if !status.success() {
        return Err(format!("dumbo speak failed: {}", out));
    }

    let parsed: SpeakOutput = serde_json::from_str(out.trim())
        .map_err(|e| format!("json parse error: {}", e))?;
    Ok(parsed)
}

#[tauri::command]
fn dumbo_voice(input: VoiceInput) -> Result<VoiceOutput, String> {
    let python = dumbo_python();
    let module_dir = dumbo_module_dir();

    let output = input.output.unwrap_or_else(|| "/tmp/dumbo_response.wav".to_string());

    let script = format!(
        r#"
import json, sys
sys.path.insert(0, ".")
from dumbo.agent import DumboAgent

cfg = DumboConfig()
agent = DumboAgent(cfg)
result = agent.voice_chat({audio:!r}, {output:!r})
print(json.dumps({{
    "transcription": result.response,
    "response": result.response,
    "emotion": {{
        "valence": result.emotion.valence,
        "arousal": result.emotion.arousal,
        "dominance": result.emotion.dominance,
    }},
    "memories_used": result.memories_used,
    "fallback": result.fallback,
    "audio_path": result.audio_path,
}}))
agent.close()
"#,
        audio = input.audio,
        output = output
    );

    let mut cmd = Command::new(&python);
    cmd.current_dir(&module_dir)
       .arg("-c")
       .arg(&script)
       .stdout(Stdio::piped())
       .stderr(Stdio::piped());

    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let reader = BufReader::new(stdout);
    let output: Result<String, _> = reader.lines().collect();
    let status = child.wait().map_err(|e| e.to_string())?;
    let out = output.map_err(|e| e.to_string())?;

    if !status.success() {
        return Err(format!("dumbo voice failed: {}", out));
    }

    let parsed: VoiceOutput = serde_json::from_str(out.trim())
        .map_err(|e| format!("json parse error: {}", e))?;
    Ok(parsed)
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

#[tauri::command]
fn dumbo_autonomous(input: AutonomousInput) -> Result<AutonomousOutput, String> {
    let python = dumbo_python();
    let module_dir = dumbo_module_dir();

    let confirmed = input.confirmed.unwrap_or(false);
    let explicit_approval = input.explicit_approval.unwrap_or(false);
    let dry_run = input.dry_run.unwrap_or(false);

    let script = format!(
        r#"
import json, sys
sys.path.insert(0, ".")
from dumbo.agent import DumboAgent

cfg = DumboConfig()
agent = DumboAgent(cfg)
result = agent.autonomous({goal:!r}, confirmed={confirmed}, explicit_approval={explicit_approval}, dry_run={dry_run})
print(json.dumps(result))
agent.close()
"#,
        goal = input.goal,
        confirmed = confirmed,
        explicit_approval = explicit_approval,
        dry_run = dry_run,
    );

    let mut cmd = Command::new(&python);
    cmd.current_dir(&module_dir)
       .arg("-c")
       .arg(&script)
       .stdout(Stdio::piped())
       .stderr(Stdio::piped());

    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let reader = BufReader::new(stdout);
    let output: Result<String, _> = reader.lines().collect();
    let status = child.wait().map_err(|e| e.to_string())?;
    let out = output.map_err(|e| e.to_string())?;

    if !status.success() {
        return Err(format!("dumbo autonomous failed: {}", out));
    }

    let parsed: AutonomousOutput = serde_json::from_str(out.trim())
        .map_err(|e| format!("json parse error: {}", e))?;
    Ok(parsed)
}

