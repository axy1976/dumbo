#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use commands::{dumbo_autonomous, dumbo_chat, dumbo_config, dumbo_speak, dumbo_voice};
use serde::Deserialize;

mod commands;

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_log::Builder::default().build())
        .invoke_handler(tauri::generate_handler![
            dumbo_chat,
            dumbo_config,
            dumbo_speak,
            dumbo_voice,
            dumbo_autonomous,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
