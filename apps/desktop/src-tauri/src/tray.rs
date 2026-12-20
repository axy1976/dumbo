//! Menu-bar (tray) icon, window show/hide and close-to-tray behaviour.

use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{
    image::Image,
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager,
};

const TRAY_ID: &str = "main";

static TRAY_VISIBLE: AtomicBool = AtomicBool::new(true);
static CLOSE_TO_TRAY: AtomicBool = AtomicBool::new(true);

pub fn show_main(app: &AppHandle) {
    crate::pet::hide_pet(app);
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Hide the main window; the floating mascot takes over.
pub fn hide_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.hide();
    }
    crate::pet::show_pet(app);
}

fn toggle_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        if w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false) {
            hide_main(app);
        } else {
            show_main(app);
        }
    }
}

#[tauri::command]
pub fn show_main_window(app: AppHandle) {
    show_main(&app);
}

#[tauri::command]
pub fn hide_main_window(app: AppHandle) {
    hide_main(&app);
}

/// Closing the window hides it (instead of quitting) while the tray icon is visible
/// or the floating mascot is on.
pub fn should_hide_on_close() -> bool {
    (TRAY_VISIBLE.load(Ordering::Relaxed) && CLOSE_TO_TRAY.load(Ordering::Relaxed)) || crate::pet::enabled()
}

pub fn setup(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show Dumbo", true, None::<&str>)?;
    let talk = MenuItem::with_id(app, "talk", "Talk to Dumbo", true, None::<&str>)?;
    let settings = MenuItem::with_id(app, "settings", "Settings…", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Dumbo", true, Some("CmdOrCtrl+Q"))?;
    let sep = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&show, &talk, &settings, &sep, &quit])?;

    let icon = Image::from_bytes(include_bytes!("../icons/tray.png"))?;

    TrayIconBuilder::with_id(TRAY_ID)
        .icon_templated(icon) // template image: adapts to light/dark menu bars
        .tooltip("Dumbo")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => show_main(app),
            "talk" => {
                let main_visible = app
                    .get_webview_window("main")
                    .map(|w| w.is_visible().unwrap_or(false))
                    .unwrap_or(false);
                if !main_visible && crate::pet::enabled() {
                    crate::pet::show_pet(app); // talk to the floating mascot
                } else {
                    show_main(app);
                }
                let _ = app.emit("dumbo://talk", ());
            }
            "settings" => {
                show_main(app);
                let _ = app.emit("dumbo://settings", ());
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

/// Show/hide the menu-bar icon (Settings → "Show in menu bar").
#[tauri::command]
pub fn set_tray_visible(app: AppHandle, visible: bool) -> Result<(), String> {
    TRAY_VISIBLE.store(visible, Ordering::Relaxed);
    if let Some(t) = app.tray_by_id(TRAY_ID) {
        t.set_visible(visible).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Keep running in the menu bar when the window is closed.
#[tauri::command]
pub fn set_close_to_tray(enabled: bool) {
    CLOSE_TO_TRAY.store(enabled, Ordering::Relaxed);
}

#[tauri::command]
pub fn quit_app(app: AppHandle) {
    app.exit(0);
}
