//! Generic, allow-listed access to the sidecar for the webview, plus streamed chat.
//!
//! The webview never sees the API token: it asks the shell (`dumbo_api`), the shell adds the
//! bearer header. Because that makes the shell a proxy, *which paths it will proxy* is a security
//! decision, so it is an explicit allow-list (and `..`, `//`, `@`, `\`, schemes are refused).
//! Voice/speak/chat keep their own typed commands; `/api/chat/stream` is only reachable through
//! `dumbo_chat_stream`.

use once_cell::sync::Lazy;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::io::{BufRead, BufReader};
use std::sync::Mutex;
use tauri::ipc::Channel;

use crate::commands::{blocking, current_token, get_sidecar};

const ALLOWED_PREFIXES: &[&str] = &[
    "/api/runs",
    "/api/approvals",
    "/api/history",
    "/api/sessions",
    "/api/memories",
    "/api/knowledge",
    "/api/reminders",
    "/api/brief",
    "/api/phone",
    "/api/devices",
    "/api/tools",
    "/api/audit",
    "/api/mcp",
    "/api/config",
];

/// Streams the user asked to stop. Checked between SSE lines.
static CANCELLED: Lazy<Mutex<HashSet<String>>> = Lazy::new(|| Mutex::new(HashSet::new()));

pub fn path_allowed(path: &str) -> bool {
    if !path.starts_with("/api/") || path.len() > 300 {
        return false;
    }
    // Traversal is judged on the path only: a search query may legitimately contain "..".
    let (route, query) = match path.split_once('?') {
        Some((r, q)) => (r, Some(q)),
        None => (path, None),
    };
    if route.contains("..") || route.contains("//") || route.contains('@') {
        return false;
    }
    if path.contains('\\') || path.contains('#') || path.chars().any(|c| c.is_control() || c == ' ') {
        return false;
    }
    if query.map_or(false, |q| q.contains('@')) {
        return false; // the UI percent-encodes queries; a bare @ would be a userinfo trick
    }
    ALLOWED_PREFIXES.iter().any(|p| {
        route == *p || route.starts_with(&format!("{}/", p))
    })
}

/// One JSON request to the sidecar. Error text carries the server's `detail` so the UI can
/// show "approval is already approved" instead of a bare status code.
pub fn request(base: &str, token: &str, method: &str, path: &str, body: Option<&Value>) -> Result<Value, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(180))
        .build()
        .map_err(|e| e.to_string())?;
    let url = format!("{}{}", base, path);
    let mut rb = match method {
        "GET" => client.get(&url),
        "POST" => client.post(&url),
        "PATCH" => client.patch(&url),
        "DELETE" => client.delete(&url),
        other => return Err(format!("method not allowed: {}", other)),
    }
    .bearer_auth(token);
    if let Some(b) = body {
        rb = rb.json(b);
    }
    let resp = rb.send().map_err(|e| format!("sidecar request failed: {}", e))?;
    let status = resp.status();
    let text = resp.text().map_err(|e| e.to_string())?;
    if !status.is_success() {
        let detail = serde_json::from_str::<Value>(&text)
            .ok()
            .and_then(|v| v.get("detail").and_then(|d| d.as_str().map(String::from)))
            .unwrap_or_default();
        return Err(format!("HTTP {}: {}", status.as_u16(), detail));
    }
    if text.trim().is_empty() {
        return Ok(Value::Null);
    }
    serde_json::from_str(&text).map_err(|e| format!("failed to parse sidecar response: {}", e))
}

/// Incremental Server-Sent-Events parser: feed it one line at a time (without the newline).
#[derive(Default)]
pub struct SseParser {
    event: String,
    data: Vec<String>,
}

impl SseParser {
    /// Returns `(event, data)` when a blank line completes an event that had data.
    pub fn feed(&mut self, line: &str) -> Option<(String, String)> {
        let line = line.trim_end_matches('\r');
        if line.is_empty() {
            let out = if self.data.is_empty() {
                None
            } else {
                let ev = if self.event.is_empty() { "message".to_string() } else { self.event.clone() };
                Some((ev, self.data.join("\n")))
            };
            self.event.clear();
            self.data.clear();
            return out;
        }
        if line.starts_with(':') {
            return None; // comment / keep-alive
        }
        let (field, value) = match line.split_once(':') {
            Some((f, v)) => (f, v.strip_prefix(' ').unwrap_or(v)),
            None => (line, ""),
        };
        match field {
            "event" => self.event = value.to_string(),
            "data" => self.data.push(value.to_string()),
            _ => {} // id:, retry:, unknown fields
        }
        None
    }
}

/// Stream `/api/chat/stream`, calling `on_event({event, data})` for each SSE event.
/// Stops when `cancelled()` is true, `on_event` returns false (the webview went away), or the
/// stream ends. Dropping the response closes the socket; the sidecar then cancels generation
/// between tokens and still records the partial reply.
pub fn stream_chat(
    base: &str,
    token: &str,
    message: &str,
    cancelled: &dyn Fn() -> bool,
    on_event: &mut dyn FnMut(Value) -> bool,
) -> Result<(), String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(None) // a long answer is not a failed request
        .connect_timeout(std::time::Duration::from_secs(10))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .post(format!("{}/api/chat/stream", base))
        .bearer_auth(token)
        .json(&json!({ "message": message }))
        .send()
        .map_err(|e| format!("sidecar request failed: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("sidecar returned HTTP {}", resp.status().as_u16()));
    }

    let mut reader = BufReader::new(resp);
    let mut parser = SseParser::default();
    let mut line = String::new();
    loop {
        if cancelled() {
            return Ok(());
        }
        line.clear();
        let n = reader.read_line(&mut line).map_err(|e| format!("stream interrupted: {}", e))?;
        if n == 0 {
            return Ok(());
        }
        if let Some((event, data)) = parser.feed(line.trim_end_matches('\n')) {
            let parsed: Value = serde_json::from_str(&data).unwrap_or(Value::String(data));
            let terminal = event == "done" || event == "error";
            let keep_going = on_event(json!({ "event": event, "data": parsed }));
            if !keep_going || terminal {
                return Ok(());
            }
        }
    }
}

#[tauri::command]
pub async fn dumbo_api(method: String, path: String, body: Option<Value>) -> Result<Value, String> {
    if !path_allowed(&path) {
        return Err(format!("path not allowed: {}", path));
    }
    blocking(move || {
        let base = get_sidecar()?;
        let token = current_token()?;
        request(&base, &token, &method.to_uppercase(), &path, body.as_ref())
    })
    .await
}

#[tauri::command]
pub async fn dumbo_chat_stream(message: String, stream_id: String, on_event: Channel<Value>) -> Result<(), String> {
    blocking(move || {
        let base = get_sidecar()?;
        let token = current_token()?;
        if let Ok(mut s) = CANCELLED.lock() {
            s.remove(&stream_id);
        }
        let id = stream_id.clone();
        let result = stream_chat(
            &base,
            &token,
            &message,
            &|| CANCELLED.lock().map(|s| s.contains(&id)).unwrap_or(false),
            &mut |ev| on_event.send(ev).is_ok(),
        );
        if let Ok(mut s) = CANCELLED.lock() {
            s.remove(&stream_id);
        }
        result
    })
    .await
}

#[tauri::command]
pub fn dumbo_chat_cancel(stream_id: String) {
    if let Ok(mut s) = CANCELLED.lock() {
        s.insert(stream_id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn allow_list_accepts_only_the_intended_api_surface() {
        for ok in [
            "/api/runs", "/api/runs/run_abc/resume", "/api/approvals", "/api/approvals?status=pending",
            "/api/approvals/apr_x/approve", "/api/memories/stats", "/api/memories/12", "/api/history?limit=20",
            "/api/sessions/new", "/api/tools", "/api/audit?limit=50", "/api/mcp", "/api/config",
            "/api/knowledge", "/api/knowledge/sources", "/api/knowledge/sources/remove", "/api/knowledge/scan",
            "/api/knowledge/search?q=how%20do%20I%20water", "/api/knowledge/search?q=hmm...&k=3",
            "/api/reminders", "/api/reminders/due?unnotified=true", "/api/reminders/parse", "/api/reminders/rem_ab12/done",
            "/api/reminders/rem_ab12/snooze", "/api/reminders/rem_ab12/notified", "/api/brief",
            "/api/phone", "/api/phone/enable", "/api/phone/disable", "/api/phone/pairing", "/api/devices/dev_ab12cd",
        ] {
            assert!(path_allowed(ok), "should allow {ok}");
        }
    }

    #[test]
    fn allow_list_refuses_everything_else() {
        for bad in [
            "/api/health", "/api/chat", "/api/chat/stream", "/api/speak", "/api/voice", "/api/autonomous",
            "/api/runsx", "/api/runs/../chat", "/api/runs//x", "/api/runs/x@evil.example", "/api/runs\\x",
            "http://evil.example/api/runs", "//evil.example/api/runs", "/etc/passwd", "api/runs", "",
            "/api/runs/x y", "/api/runs/x\n", "/api/runs#frag", "/apix/runs",
            "/api/knowledge/../chat", "/api/knowledge/search?q=a b", "/api/knowledge/search?q=a#b",
            "/api/knowledge/search?q=x@evil.example", "/api/knowledgebase", "/api/knowledgex?q=1",
            "/api/reminders/../chat", "/api/reminders//x", "/api/remindersx", "/api/briefing", "/api/reminders/x y/done",
            "/api/pair", "/api/phones", "/api/phonex/enable", "/api/devicesx", "/api/devices/../memories", "/api/phone//enable",
            "/api/devices/dev_x@evil.example",
        ] {
            assert!(!path_allowed(bad), "should refuse {bad:?}");
        }
        assert!(!path_allowed(&format!("/api/runs/{}", "a".repeat(400))));
    }

    fn feed_all(input: &str) -> Vec<(String, String)> {
        let mut p = SseParser::default();
        input.split('\n').filter_map(|l| p.feed(l)).collect()
    }

    #[test]
    fn sse_parses_the_sidecar_format() {
        let evs = feed_all("event: token\ndata: {\"t\": \"Hel\"}\n\nevent: token\ndata: {\"t\": \"lo\"}\n\nevent: done\ndata: {\"response\": \"Hello\"}\n\n");
        assert_eq!(evs.len(), 3);
        assert_eq!(evs[0], ("token".to_string(), "{\"t\": \"Hel\"}".to_string()));
        assert_eq!(evs[2].0, "done");
    }

    #[test]
    fn sse_handles_crlf_comments_multiline_data_and_noise() {
        let evs = feed_all(": keep-alive\r\nevent: token\r\ndata: a\r\ndata: b\r\nid: 7\r\nretry: 1000\r\n\r\n\r\nevent: orphan\r\n\r\ndata: bare\r\n\r\n");
        assert_eq!(evs, vec![("token".to_string(), "a\nb".to_string()), ("message".to_string(), "bare".to_string())]);
    }

    #[test]
    fn sse_event_without_data_is_dropped_and_state_resets() {
        let evs = feed_all("event: x\n\ndata: y\n\n");
        assert_eq!(evs, vec![("message".to_string(), "y".to_string())]); // the stale "x" did not leak into the next event
    }

    /// Runs the *real* request/stream code against a live sidecar. Ignored by default:
    ///   DUMBO_TEST_URL=http://127.0.0.1:PORT DUMBO_TEST_TOKEN=… cargo test --offline -- --ignored
    #[test]
    #[ignore]
    fn against_a_live_sidecar() {
        let base = std::env::var("DUMBO_TEST_URL").expect("DUMBO_TEST_URL");
        let token = std::env::var("DUMBO_TEST_TOKEN").expect("DUMBO_TEST_TOKEN");

        // bearer header is attached; a wrong token is a 401 with a readable error
        assert!(request(&base, "wrong-token-wrong-token", "GET", "/api/approvals", None).unwrap_err().contains("HTTP 401"));
        assert!(request(&base, &token, "GET", "/api/approvals", None).unwrap().is_array());

        // 404 detail comes through
        let e = request(&base, &token, "POST", "/api/approvals/apr_nope/approve", Some(&json!({}))).unwrap_err();
        assert!(e.contains("HTTP 404") && e.contains("Unknown approval"), "{e}");

        // streaming: tokens first, then exactly one done event, and the reply text matches
        let mut tokens = 0;
        let mut text = String::new();
        let mut done = None;
        stream_chat(&base, &token, "Say hello in five words.", &|| false, &mut |ev| {
            match ev["event"].as_str() {
                Some("token") => { tokens += 1; text.push_str(ev["data"]["t"].as_str().unwrap_or("")); }
                Some("done") => done = Some(ev["data"].clone()),
                other => panic!("unexpected event {:?}", other),
            }
            true
        }).unwrap();
        let done = done.expect("a done event");
        assert!(tokens > 1, "expected several token events, got {tokens}");
        assert_eq!(done["response"].as_str().unwrap().trim(), text.trim());

        // cancellation stops the stream early without error
        let seen = std::cell::Cell::new(0u32);
        stream_chat(&base, &token, "Write a very long story about a dragon chef.", &|| seen.get() >= 5, &mut |_| { seen.set(seen.get() + 1); true }).unwrap();
        assert_eq!(seen.get(), 5, "the stream must stop as soon as it is cancelled");
    }
}
