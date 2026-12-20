//! Tells the user when a reminder comes due — even when the window is tucked away in the tray.
//!
//! The core never pushes: a reminder is "due" when its time has passed (computed on read). This
//! thread asks the core every few seconds, shows a system notification for each reminder it has
//! not announced yet, and only then tells the core it did (so a notification that failed to show
//! is tried again, and one that showed is never repeated). It only talks to a sidecar that is
//! already running — it never starts one.
//!
//! The text of a reminder is the user's own words, so it is passed to the notification as data
//! (AppleScript `argv`), never spliced into script source.

use serde_json::Value;

use crate::commands::{current_token, running_base};
use crate::proxy::request;

const POLL_SECS: u64 = 20;
const MAX_TITLE: usize = 60;
const MAX_BODY: usize = 200;

/// Keep notification text short, single-line and harmless to a command line.
pub fn clean(text: &str, max: usize) -> String {
    let one_line: String = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let mut out: String = one_line.chars().take(max).collect();
    if out.starts_with('-') {
        out.insert(0, ' '); // osascript would read a leading "-" as one of its own options
    }
    out
}

/// `osascript` argument list for one notification. Title and body are *arguments*, not script text.
pub fn notification_argv(title: &str, body: &str) -> Vec<String> {
    vec![
        "osascript".into(),
        "-e".into(),
        "on run argv".into(),
        "-e".into(),
        "display notification (item 2 of argv) with title (item 1 of argv)".into(),
        "-e".into(),
        "end run".into(),
        clean(title, MAX_TITLE),
        clean(body, MAX_BODY),
    ]
}

/// `(id, text)` for each reminder in a `/api/reminders/due` answer that has a usable id.
pub fn due_items(v: &Value) -> Vec<(String, String)> {
    v.get("reminders")
        .and_then(|r| r.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|r| {
                    let id = r.get("id")?.as_str()?;
                    if !id.starts_with("rem_") || id.len() <= 4 || !id[4..].chars().all(|c| c.is_ascii_alphanumeric()) {
                        return None; // the id goes into a URL path: accept only what the core makes
                    }
                    Some((id.to_string(), r.get("text").and_then(|t| t.as_str()).unwrap_or("").to_string()))
                })
                .collect()
        })
        .unwrap_or_default()
}

/// One round: fetch what is due and not yet announced, announce each, then record that we did.
/// `fetch(method, path)` and `show(title, body)` are injected so this can be tested without a core
/// or a screen. Returns how many were announced.
pub fn poll_once(
    fetch: &dyn Fn(&str, &str) -> Result<Value, String>,
    show: &dyn Fn(&str, &str) -> bool,
) -> usize {
    let due = match fetch("GET", "/api/reminders/due?unnotified=true") {
        Ok(v) => due_items(&v),
        Err(_) => return 0,
    };
    let mut n = 0;
    for (id, text) in due {
        if show("Dumbo — reminder", &text) {
            // If this fails the reminder is announced again next round, which beats never telling the user.
            let _ = fetch("POST", &format!("/api/reminders/{}/notified", id));
            n += 1;
        }
    }
    n
}

#[cfg(target_os = "macos")]
fn show_native(title: &str, body: &str) -> bool {
    let argv = notification_argv(title, body);
    std::process::Command::new(&argv[0])
        .args(&argv[1..])
        .env_remove("DUMBO_API_TOKEN")
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

#[cfg(not(target_os = "macos"))]
fn show_native(_title: &str, _body: &str) -> bool {
    false // not implemented on this platform yet: the in-app banner still shows it
}

pub fn start() {
    std::thread::spawn(|| loop {
        std::thread::sleep(std::time::Duration::from_secs(POLL_SECS));
        let (Some(base), Ok(token)) = (running_base(), current_token()) else { continue };
        poll_once(&|m, p| request(&base, &token, m, p, None), &show_native);
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::cell::RefCell;

    #[test]
    fn text_is_data_not_script_and_is_tidied() {
        let argv = notification_argv("Dumbo — reminder", "call Mum\n\"; do shell script \"rm -rf ~\" --");
        assert_eq!(argv[0], "osascript");
        // the script is fixed text; the user's words are only the last two arguments
        assert_eq!(argv[2], "on run argv");
        assert!(argv[4].contains("item 2 of argv") && !argv[4].contains("Mum") && !argv[4].contains("rm -rf"));
        assert_eq!(argv.len(), 9);
        assert!(!argv[8].contains('\n') && argv[8].starts_with("call Mum"));
    }

    #[test]
    fn leading_dash_is_not_an_option_and_length_is_capped() {
        assert_eq!(clean("-e evil", 50), " -e evil");
        assert_eq!(clean(&"x".repeat(500), MAX_BODY).chars().count(), MAX_BODY);
        assert_eq!(clean("a\t\tb\r\nc", 50), "a b c");
        assert_eq!(clean("a\u{7}b\u{1b}[31mc", 50), "a b [31mc"); // bell / escape never reach the screen as controls
    }

    #[test]
    fn only_core_made_ids_are_used() {
        let v = json!({"reminders": [
            {"id": "rem_ab12cd34ef56", "text": "ok"},
            {"id": "rem_../../api/runs", "text": "path trick"},
            {"id": "x", "text": "bad"},
            {"text": "no id"},
            {"id": "rem_", "text": "empty suffix"},
        ]});
        let got = due_items(&v);
        assert_eq!(got, vec![("rem_ab12cd34ef56".to_string(), "ok".to_string())]);
        assert!(!got.iter().any(|(id, _)| id.contains('/') || id.contains('.')));
        assert_eq!(due_items(&json!({})), vec![]);
        assert_eq!(due_items(&json!({"reminders": "nope"})), vec![]);
    }

    #[test]
    fn announces_then_records_and_a_failed_notification_is_retried() {
        let calls: RefCell<Vec<String>> = RefCell::new(vec![]);
        let fetch = |m: &str, p: &str| -> Result<Value, String> {
            calls.borrow_mut().push(format!("{} {}", m, p));
            if p.starts_with("/api/reminders/due") {
                Ok(json!({"reminders": [{"id": "rem_a1", "text": "first"}, {"id": "rem_b2", "text": "second"}]}))
            } else {
                Ok(Value::Null)
            }
        };
        // the screen refuses the first one only
        let shown: RefCell<Vec<String>> = RefCell::new(vec![]);
        let show = |_t: &str, b: &str| -> bool {
            shown.borrow_mut().push(b.to_string());
            b != "first"
        };
        assert_eq!(poll_once(&fetch, &show), 1);
        assert_eq!(*shown.borrow(), vec!["first", "second"]);
        let c = calls.borrow();
        assert!(c.contains(&"POST /api/reminders/rem_b2/notified".to_string()));
        assert!(!c.iter().any(|x| x.contains("rem_a1/notified")), "a notification that did not show must not be recorded: {:?}", c);
    }

    #[test]
    fn a_core_that_is_down_or_slow_announces_nothing() {
        let show = |_: &str, _: &str| -> bool { panic!("must not show anything") };
        assert_eq!(poll_once(&|_, _| Err("sidecar request failed".into()), &show), 0);
        assert_eq!(poll_once(&|_, _| Ok(json!({"reminders": []})), &show), 0);
    }
}
