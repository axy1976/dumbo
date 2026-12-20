//! The floating desktop mascot: a small transparent, always-on-top window that appears when the
//! main window is closed or hidden. The physics (gravity, drag, throw) live in the web layer
//! (`Pet.tsx`); this module shows/hides the window and moves it.

use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition};

static PET_ENABLED: AtomicBool = AtomicBool::new(true);

pub fn enabled() -> bool {
    PET_ENABLED.load(Ordering::Relaxed)
}

/// Drop the mascot in from where the main window was.
pub fn show_pet(app: &AppHandle) {
    if !enabled() {
        return;
    }
    let Some(pet) = app.get_webview_window("pet") else { return };
    if pet.is_visible().unwrap_or(false) {
        return;
    }
    if let (Some(main), Ok(psize)) = (app.get_webview_window("main"), pet.outer_size()) {
        if let (Ok(pos), Ok(size)) = (main.outer_position(), main.outer_size()) {
            let x = pos.x + (size.width as i32 - psize.width as i32) / 2;
            let y = pos.y + (size.height as i32) / 4;
            let _ = pet.set_position(PhysicalPosition::new(x, y));
        }
    }
    let _ = pet.show();
    let _ = app.emit("pet://spawn", ());
}

pub fn hide_pet(app: &AppHandle) {
    if let Some(pet) = app.get_webview_window("pet") {
        let _ = app.emit("pet://hide", ());
        let _ = pet.hide();
    }
}

/// Settings → "Floating mascot when the window is closed".
#[tauri::command]
pub fn set_pet_enabled(app: AppHandle, enabled: bool) {
    PET_ENABLED.store(enabled, Ordering::Relaxed);
    if !enabled {
        hide_pet(&app);
    } else if let Some(main) = app.get_webview_window("main") {
        // Turning it on while the window is already hidden should show it right away.
        if !main.is_visible().unwrap_or(true) {
            show_pet(&app);
        }
    }
}

/// Called every frame by the physics loop (physical pixels).
#[tauri::command]
pub fn pet_move(app: AppHandle, x: f64, y: f64) {
    if let Some(pet) = app.get_webview_window("pet") {
        let _ = pet.set_position(PhysicalPosition::new(x.round() as i32, y.round() as i32));
    }
}
