#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]
use std::{path::PathBuf, process::Command};

#[cfg(target_os = "windows")]
fn message(text: &str) {
    #[link(name = "user32")]
    extern "system" {
        fn MessageBoxW(
            hwnd: *mut std::ffi::c_void,
            text: *const u16,
            caption: *const u16,
            flags: u32,
        ) -> i32;
    }
    let text: Vec<u16> = text.encode_utf16().chain(Some(0)).collect();
    let caption: Vec<u16> = "Photo Founder".encode_utf16().chain(Some(0)).collect();
    unsafe {
        MessageBoxW(std::ptr::null_mut(), text.as_ptr(), caption.as_ptr(), 0x10);
    }
}
#[cfg(not(target_os = "windows"))]
fn message(text: &str) {
    eprintln!("{text}");
}

fn main() {
    let Ok(exe) = std::env::current_exe() else {
        return;
    };
    let root = exe.parent().unwrap_or(std::path::Path::new("."));
    let mut candidates = Vec::<PathBuf>::new();
    if let Some(p) = std::env::var_os("PHOTO_FOUNDER_PYTHON") {
        candidates.push(p.into());
    }
    candidates.push(root.join(".venv/Scripts/pythonw.exe"));
    if let Some(p) = root.parent() {
        candidates.push(p.join(".venv/Scripts/pythonw.exe"));
    }
    if let Some(home) = std::env::var_os("USERPROFILE") {
        candidates
            .push(PathBuf::from(home).join("Desktop/Photo Founder/.venv/Scripts/pythonw.exe"));
    }
    let Some(python) = candidates.into_iter().find(|p| p.is_file()) else {
        message("Python arayüz ortamı bulunamadı. Eski Photo Founder .venv klasörünü koruyun veya PHOTO_FOUNDER_PYTHON değişkenini pythonw.exe yoluna ayarlayın.");
        return;
    };
    if let Err(e) = Command::new(python)
        .arg(root.join("ui/app.py"))
        .current_dir(root.join("ui"))
        .spawn()
    {
        message(&format!("Photo Founder başlatılamadı: {e}"));
    }
}
