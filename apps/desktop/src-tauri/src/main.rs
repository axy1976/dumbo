#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod notify;
mod proxy;
mod pet;
mod tray;

use tauri::Manager;

fn main() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_log::Builder::default()
                .level(log::LevelFilter::Info)
                .build(),
        )
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .setup(|app| {
            tray::setup(app.handle())?;
            notify::start();
            // `DUMBO_START_HIDDEN=1` starts with the window tucked away (mascot only).
            if std::env::var_os("DUMBO_START_HIDDEN").is_some() {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_millis(3500));
                    tray::hide_main(&handle);
                });
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" && tray::should_hide_on_close() {
                    api.prevent_close();
                    tray::hide_main(window.app_handle());
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::dumbo_chat,
            commands::dumbo_config,
            commands::dumbo_speak,
            commands::dumbo_speak_b64,
            commands::dumbo_voice,
            commands::dumbo_voice_b64,
            commands::dumbo_autonomous,
            commands::dumbo_models,
            commands::dumbo_shutdown,
            proxy::dumbo_api,
            proxy::dumbo_chat_stream,
            proxy::dumbo_chat_cancel,
            tray::set_tray_visible,
            tray::set_close_to_tray,
            tray::quit_app,
            tray::show_main_window,
            tray::hide_main_window,
            pet::set_pet_enabled,
            pet::pet_move,
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|_app, event| match event {
            tauri::RunEvent::Exit => commands::shutdown_sidecar(),
            // Clicking the Dock icon while the window is hidden brings it back.
            #[cfg(target_os = "macos")]
            tauri::RunEvent::Reopen { .. } => tray::show_main(_app),
            _ => {}
        });
}
