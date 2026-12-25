#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::process::Command;

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct DeviceSummary {
    pub id: String,
    pub state: String,
    pub is_wireless: bool,
}

#[tauri::command]
fn list_adb_devices() -> Result<Vec<DeviceSummary>, String> {
    let mut client = airlink_core::AdbClient::new("127.0.0.1:5037");
    let raw = client.list_devices().map_err(|e| e.to_string())?;
    let mut out = Vec::new();
    for line in raw.lines() {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.len() >= 2 && parts[1] == "device" {
            let id = parts[0].to_string();
            let is_wireless = id.contains(':');
            out.push(DeviceSummary {
                id,
                state: parts[1].to_string(),
                is_wireless,
            });
        }
    }
    Ok(out)
}

#[tauri::command]
fn push_url_native(device_id: String, url: String) -> Result<String, String> {
    if !(url.starts_with("http://") || url.starts_with("https://")) {
        return Err("仅允许 http:// 或 https:// 链接".to_string());
    }
    if url.chars().any(|c| c.is_control() || c == '\'' || c == '"' || c == ' ') {
        return Err("链接包含不安全字符".to_string());
    }
    let mut client = airlink_core::AdbClient::new("127.0.0.1:5037");
    let cmd = format!(
        "am start --user 0 -a android.intent.action.VIEW -d '{}'",
        url
    );
    client.shell(&device_id, &cmd).map_err(|e| e.to_string())
}

#[tauri::command]
fn open_url_external(url: String) -> Result<bool, String> {
    if !(url.starts_with("http://") || url.starts_with("https://")) {
        return Err("无效链接".to_string());
    }
    #[cfg(target_os = "windows")]
    let status = Command::new("cmd").args(["/C", "start", "", &url]).status();
    #[cfg(target_os = "macos")]
    let status = Command::new("open").arg(&url).status();
    #[cfg(all(unix, not(target_os = "macos")))]
    let status = Command::new("xdg-open").arg(&url).status();

    status.map(|s| s.success()).map_err(|e| e.to_string())
}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            list_adb_devices,
            push_url_native,
            open_url_external
        ])
        .run(tauri::generate_context!())
        .expect("error while running AirLink Pro Tauri application");
}
