use std::{
    collections::HashMap,
    fs,
    io::Write,
    path::{Path, PathBuf},
    sync::{atomic::{AtomicBool, Ordering}, Arc, Mutex},
    time::Instant,
};

#[cfg(windows)]
use std::{ffi::OsString, os::windows::ffi::OsStringExt};

#[cfg(desktop)]
use std::io::Read;
#[cfg(desktop)]
use portable_pty::{native_pty_system, CommandBuilder, MasterPty, PtySize};
use serde::Deserialize;
use serde::Serialize;
use sha2::{Digest, Sha256};
#[cfg(desktop)]
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem, Submenu};
#[cfg(desktop)]
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    webview::PageLoadEvent, AppHandle, Emitter, LogicalPosition, LogicalSize, Manager,
    PhysicalPosition, Rect, State, WebviewBuilder, WebviewUrl,
};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::process::CommandChild;
#[cfg(not(debug_assertions))]
use tauri_plugin_shell::{process::CommandEvent, ShellExt};
use tauri_plugin_updater::UpdaterExt;

#[cfg(windows)]
#[link(name = "user32")]
extern "system" {
    fn OpenClipboard(owner: *mut std::ffi::c_void) -> i32;
    fn CloseClipboard() -> i32;
    fn GetClipboardData(format: u32) -> *mut std::ffi::c_void;
}

#[cfg(windows)]
#[link(name = "shell32")]
extern "system" {
    fn DragQueryFileW(drop: *mut std::ffi::c_void, index: u32, path: *mut u16, length: u32) -> u32;
}

#[cfg(desktop)]
mod media;
mod product;
use product::{env_name, home_data_dir, product};

const PREVIEW_WEBVIEW_PREFIX: &str = "preview-";
#[cfg(desktop)]
const PREVIEW_TAB_ACTIONS_POPUP: &str = "preview-tab-actions-popup";
const MAX_PREVIEW_WEBVIEWS: usize = 16;
const PARKED_PREVIEW_COORDINATE: f64 = -10_000.0;
static IS_QUITTING: AtomicBool = AtomicBool::new(false);

#[cfg(desktop)]
#[derive(Default)]
struct TerminalSessions(Mutex<HashMap<String, TerminalSession>>);

#[cfg(desktop)]
struct TerminalSession {
    writer: Box<dyn Write + Send>,
    master: Box<dyn MasterPty + Send>,
    child: Box<dyn portable_pty::Child + Send>,
}

#[cfg(desktop)]
impl Drop for TerminalSessions {
    fn drop(&mut self) {
        if let Ok(sessions) = self.0.get_mut() {
            for session in sessions.values_mut() {
                let _ = session.child.kill();
            }
        }
    }
}

#[cfg(desktop)]
#[derive(Serialize, Clone)]
struct TerminalOutput {
    session_id: String,
    data: Vec<u8>,
}

#[cfg(desktop)]
#[tauri::command]
fn terminal_start(
    app: AppHandle,
    sessions: State<'_, TerminalSessions>,
    session_id: String,
    directory: String,
    cols: u16,
    rows: u16,
) -> Result<(), String> {
    let directory = PathBuf::from(directory)
        .canonicalize()
        .map_err(|error| format!("Unable to open the project directory: {error}"))?;
    if !directory.is_dir() {
        return Err("The terminal working directory is not a directory".into());
    }

    let pty_system = native_pty_system();
    let pair = pty_system
        .openpty(PtySize {
            rows: rows.max(1),
            cols: cols.max(1),
            pixel_width: 0,
            pixel_height: 0,
        })
        .map_err(|error| error.to_string())?;
    #[cfg(windows)]
    let mut command = CommandBuilder::new("powershell.exe");
    #[cfg(windows)]
    {
        let shell_directory = windows_terminal_directory(&directory).replace('\'', "''");
        command.args(["-NoLogo", "-NoProfile", "-NoExit", "-Command"]);
        let shell_setup = format!(
            "chcp 65001 > $null; $utf8 = [System.Text.UTF8Encoding]::new($false); [Console]::InputEncoding = $utf8; [Console]::OutputEncoding = $utf8; $OutputEncoding = $utf8; Import-Module PSReadLine -ErrorAction SilentlyContinue; Set-PSReadLineOption -Colors @{{ Command = 'DarkCyan' }} -ErrorAction SilentlyContinue; Set-Location -LiteralPath '{shell_directory}'"
        );
        let prompt_setup = r#"function global:prompt {
            $haExitCode = if ($null -ne $global:LASTEXITCODE) { $global:LASTEXITCODE } elseif ($?) { 0 } else { 1 }
            $global:LASTEXITCODE = $null
            [Console]::WriteLine('__HYPERAGENT_PROMPT__:' + $haExitCode)
            'PS ' + (Get-Location).Path + '> '
        }"#;
        command.arg(format!("{shell_setup}; {prompt_setup}"));
    }
    #[cfg(not(windows))]
    let mut command =
        CommandBuilder::new(std::env::var("SHELL").unwrap_or_else(|_| "/bin/sh".into()));
    command.cwd(directory);
    let child = pair
        .slave
        .spawn_command(command)
        .map_err(|error| error.to_string())?;
    drop(pair.slave);
    let reader = pair
        .master
        .try_clone_reader()
        .map_err(|error| error.to_string())?;
    let writer = pair
        .master
        .take_writer()
        .map_err(|error| error.to_string())?;
    let id_for_reader = session_id.clone();
    std::thread::spawn(move || terminal_read_output(app, id_for_reader, reader));
    let session = TerminalSession {
        writer,
        master: pair.master,
        child,
    };
    sessions
        .0
        .lock()
        .map_err(|_| "Terminal session registry is unavailable".to_string())?
        .insert(session_id, session);
    Ok(())
}

#[cfg(windows)]
fn windows_terminal_directory(path: &Path) -> String {
    let path = path.to_string_lossy();
    if let Some(unc_path) = path.strip_prefix(r"\\?\UNC\") {
        return format!(r"\\{unc_path}");
    }
    path.strip_prefix(r"\\?\")
        .unwrap_or(&path)
        .to_string()
}

#[cfg(windows)]
#[tauri::command]
fn read_clipboard_file_paths() -> Result<Vec<PathBuf>, String> {
    unsafe {
        if OpenClipboard(std::ptr::null_mut()) == 0 {
            return Err("Unable to read the Windows clipboard".into());
        }
        let result = (|| {
            let drop = GetClipboardData(15);
            if drop.is_null() {
                return Ok(Vec::new());
            }
            let count = DragQueryFileW(drop, u32::MAX, std::ptr::null_mut(), 0);
            let mut paths = Vec::with_capacity(count as usize);
            for index in 0..count {
                let length = DragQueryFileW(drop, index, std::ptr::null_mut(), 0);
                let mut buffer = vec![0_u16; length as usize + 1];
                let copied = DragQueryFileW(drop, index, buffer.as_mut_ptr(), buffer.len() as u32);
                if copied > 0 {
                    paths.push(PathBuf::from(OsString::from_wide(&buffer[..copied as usize])));
                }
            }
            Ok(paths)
        })();
        let _ = CloseClipboard();
        result
    }
}

#[cfg(target_os = "macos")]
#[tauri::command]
fn read_clipboard_file_paths() -> Result<Vec<PathBuf>, String> {
    // Read Finder file URLs via NSPasteboard, never interpret plain text as paths.
    let mut clipboard = arboard::Clipboard::new().map_err(|error| error.to_string())?;
    match clipboard.get().file_list() {
        Ok(paths) => Ok(paths),
        Err(arboard::Error::ContentNotAvailable) => Ok(Vec::new()),
        Err(error) => Err(format!("Unable to read the macOS clipboard: {error}")),
    }
}

#[cfg(any(windows, target_os = "macos"))]
#[tauri::command(async)]
fn copy_clipboard_files_to_directory(paths: Vec<PathBuf>, directory: String) -> Result<Vec<String>, String> {
    use std::fs::OpenOptions;
    use std::io::copy;

    let destination_directory = PathBuf::from(directory)
        .canonicalize()
        .map_err(|error| format!("Unable to open the destination directory: {error}"))?;
    if !destination_directory.is_dir() {
        return Err("The destination is not a directory".into());
    }
    let mut copied_names = Vec::with_capacity(paths.len());
    for source in paths {
        let metadata = std::fs::metadata(&source).map_err(|error| format!("Unable to read {}: {error}", source.display()))?;
        if !metadata.is_file() {
            return Err(format!("{} is not a file", source.display()));
        }
        let name = source.file_name().ok_or_else(|| "A clipboard item has no file name".to_string())?;
        let target = destination_directory.join(name);
        let mut input = std::fs::File::open(&source).map_err(|error| error.to_string())?;
        let mut output = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&target)
            .map_err(|error| match error.kind() {
                std::io::ErrorKind::AlreadyExists => "destination_exists".to_string(),
                _ => format!("Unable to create {}: {error}", target.display()),
            })?;
        if let Err(error) = copy(&mut input, &mut output) {
            let _ = std::fs::remove_file(&target);
            return Err(format!("Unable to copy {}: {error}", source.display()));
        }
        copied_names.push(name.to_string_lossy().into_owned());
    }
    Ok(copied_names)
}

#[cfg(desktop)]
fn terminal_read_output(app: AppHandle, session_id: String, mut reader: Box<dyn Read + Send>) {
    let mut buffer = [0_u8; 4096];
    loop {
        match reader.read(&mut buffer) {
            Ok(0) | Err(_) => break,
            Ok(length) => {
                let data = buffer[..length].to_vec();
                let _ = app.emit(
                    "terminal-output",
                    TerminalOutput {
                        session_id: session_id.clone(),
                        data,
                    },
                );
            }
        }
    }
}

#[cfg(desktop)]
#[tauri::command]
fn terminal_write(
    sessions: State<'_, TerminalSessions>,
    session_id: String,
    data: String,
) -> Result<(), String> {
    let mut registry = sessions
        .0
        .lock()
        .map_err(|_| "Terminal session registry is unavailable".to_string())?;
    let session = registry
        .get_mut(&session_id)
        .ok_or_else(|| "Terminal session is closed".to_string())?;
    session
        .writer
        .write_all(data.as_bytes())
        .map_err(|error| error.to_string())?;
    session.writer.flush().map_err(|error| error.to_string())
}

#[cfg(desktop)]
#[tauri::command]
fn terminal_resize(
    sessions: State<'_, TerminalSessions>,
    session_id: String,
    cols: u16,
    rows: u16,
) -> Result<(), String> {
    let registry = sessions
        .0
        .lock()
        .map_err(|_| "Terminal session registry is unavailable".to_string())?;
    let session = registry
        .get(&session_id)
        .ok_or_else(|| "Terminal session is closed".to_string())?;
    session
        .master
        .resize(PtySize {
            rows: rows.max(1),
            cols: cols.max(1),
            pixel_width: 0,
            pixel_height: 0,
        })
        .map_err(|error| error.to_string())
}

#[cfg(desktop)]
#[tauri::command]
fn terminal_stop(sessions: State<'_, TerminalSessions>, session_id: String) -> Result<(), String> {
    let mut registry = sessions
        .0
        .lock()
        .map_err(|_| "Terminal session registry is unavailable".to_string())?;
    if let Some(mut session) = registry.remove(&session_id) {
        session.child.kill().map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[cfg(desktop)]
fn stop_terminal_sessions(app: &AppHandle) {
    if let Ok(mut sessions) = app.state::<TerminalSessions>().0.lock() {
        for (_, mut session) in sessions.drain() {
            let _ = session.child.kill();
        }
    }
}

fn request_app_exit(app: &AppHandle) {
    IS_QUITTING.store(true, Ordering::SeqCst);
    stop_runtime_sidecar(app);
    app.cleanup_before_exit();
    std::process::exit(0);
}

#[derive(Clone, Copy, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum CloseBehavior {
    Ask,
    MinimizeToTray,
    Quit,
}

impl Default for CloseBehavior {
    fn default() -> Self {
        Self::Ask
    }
}

fn desktop_preferences_path(app: &AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|directory| directory.join("desktop-preferences.json"))
        .map_err(|error| error.to_string())
}

fn read_close_behavior(app: &AppHandle) -> CloseBehavior {
    desktop_preferences_path(app)
        .ok()
        .and_then(|path| fs::read(path).ok())
        .and_then(|bytes| serde_json::from_slice::<CloseBehavior>(&bytes).ok())
        .unwrap_or_default()
}

fn write_close_behavior(app: &AppHandle, behavior: CloseBehavior) -> Result<(), String> {
    let path = desktop_preferences_path(app)?;
    if let Some(directory) = path.parent() {
        fs::create_dir_all(directory).map_err(|error| error.to_string())?;
    }
    let bytes = serde_json::to_vec(&behavior).map_err(|error| error.to_string())?;
    fs::write(path, bytes).map_err(|error| error.to_string())
}

#[tauri::command]
fn get_close_behavior(app: AppHandle) -> CloseBehavior {
    read_close_behavior(&app)
}

#[tauri::command]
fn set_close_behavior(app: AppHandle, behavior: CloseBehavior) -> Result<(), String> {
    write_close_behavior(&app, behavior)?;
    #[cfg(desktop)]
    update_close_behavior_menu(&app, behavior);
    Ok(())
}

#[tauri::command]
fn is_tray_supported() -> bool {
    cfg!(any(target_os = "windows", target_os = "macos"))
}

#[cfg(desktop)]
struct CloseBehaviorMenuItems {
    ask: CheckMenuItem<tauri::Wry>,
    minimize: CheckMenuItem<tauri::Wry>,
    quit: CheckMenuItem<tauri::Wry>,
}

#[cfg(desktop)]
fn update_close_behavior_menu(app: &AppHandle, behavior: CloseBehavior) {
    if let Some(items) = app.try_state::<CloseBehaviorMenuItems>() {
        let _ = items.ask.set_checked(behavior == CloseBehavior::Ask);
        let _ = items
            .minimize
            .set_checked(behavior == CloseBehavior::MinimizeToTray);
        let _ = items.quit.set_checked(behavior == CloseBehavior::Quit);
    }
}

#[cfg(desktop)]
fn show_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

#[cfg(desktop)]
fn build_system_tray(app: &tauri::App) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
    let close_behavior = read_close_behavior(&app.handle());
    let ask = CheckMenuItem::with_id(
        app,
        "close_ask",
        "每次询问",
        true,
        close_behavior == CloseBehavior::Ask,
        None::<&str>,
    )?;
    let minimize = CheckMenuItem::with_id(
        app,
        "close_minimize",
        "最小化到托盘",
        true,
        close_behavior == CloseBehavior::MinimizeToTray,
        None::<&str>,
    )?;
    let quit_on_close = CheckMenuItem::with_id(
        app,
        "close_quit",
        "退出应用",
        true,
        close_behavior == CloseBehavior::Quit,
        None::<&str>,
    )?;
    let close_behavior_menu = Submenu::with_id_and_items(
        app,
        "close_behavior",
        "关闭窗口时",
        true,
        &[&ask, &minimize, &quit_on_close],
    )?;
    let quit = MenuItem::with_id(app, "quit", "退出 HyperAgent", true, None::<&str>)?;
    let first_separator = PredefinedMenuItem::separator(app)?;
    let second_separator = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(
        app,
        &[
            &show,
            &first_separator,
            &close_behavior_menu,
            &second_separator,
            &quit,
        ],
    )?;
    let _ = app.manage(CloseBehaviorMenuItems {
        ask: ask.clone(),
        minimize: minimize.clone(),
        quit: quit_on_close.clone(),
    });

    let update_close_behavior = move |app: &AppHandle, behavior| {
        let saved = write_close_behavior(app, behavior).is_ok();
        update_close_behavior_menu(
            app,
            if saved { behavior } else { read_close_behavior(app) },
        );
        if saved {
            let _ = app.emit("desktop-close-behavior-changed", behavior);
        }
    };

    TrayIconBuilder::new()
        .icon(tauri::image::Image::from_bytes(include_bytes!("../icons/32x32.png"))?)
        .tooltip("HyperAgent")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if matches!(
                event,
                TrayIconEvent::Click {
                    button: MouseButton::Left,
                    button_state: MouseButtonState::Up,
                    ..
                }
            ) {
                show_main_window(tray.app_handle());
            }
        })
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "show" => show_main_window(app),
            "close_ask" => update_close_behavior(app, CloseBehavior::Ask),
            "close_minimize" => update_close_behavior(app, CloseBehavior::MinimizeToTray),
            "close_quit" => update_close_behavior(app, CloseBehavior::Quit),
            "quit" => request_app_exit(app),
            _ => {}
        })
        .build(app)?;
    Ok(())
}

#[cfg(target_os = "windows")]
fn configure_webview2_loopback_resolution() {
    const ENV_KEY: &str = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS";
    const HOST_RESOLVER_RULE: &str = "--host-resolver-rules=\"MAP localhost 127.0.0.1\"";

    let existing = std::env::var(ENV_KEY).unwrap_or_default();
    if existing.contains("--host-resolver-rules") {
        return;
    }
    let arguments = if existing.trim().is_empty() {
        HOST_RESOLVER_RULE.to_string()
    } else {
        format!("{existing} {HOST_RESOLVER_RULE}")
    };
    std::env::set_var(ENV_KEY, arguments);
}

#[cfg(not(target_os = "windows"))]
fn configure_webview2_loopback_resolution() {}
const PREVIEW_LINK_INTERCEPTOR: &str = r#"
(() => {
  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!(event.target instanceof Element)) return;
    const anchor = event.target.closest("a[href]");
    if (!(anchor instanceof HTMLAnchorElement) || anchor.hasAttribute("download")) return;
    // Intercept every HTTP(S) link, including target="_blank". On macOS the
    // WKWebView swallows native target="_blank" navigation (the new-window
    // request is denied before on_new_window fires), so routing blank links
    // through window.open keeps navigation consistent across platforms.
    const target = new URL(anchor.href, window.location.href);
    if (target.protocol !== "http:" && target.protocol !== "https:") return;
    const current = new URL(window.location.href);
    if (target.origin === current.origin && target.pathname === current.pathname && target.search === current.search && target.hash === current.hash) return;
    if (target.origin === current.origin && target.pathname === current.pathname && target.search === current.search && target.hash !== current.hash) return;
    event.preventDefault();
    window.open(target.href, "_blank", "noopener");
  }, true);
})();
"#;

#[derive(Default)]
struct PreviewWebviewRegistry(Mutex<PreviewWebviewState>);

#[derive(Default)]
struct PreviewWebviewState {
    webviews: HashMap<String, tauri::Webview>,
    active_label: Option<String>,
    latest_layout_epoch: u64,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewTabActionsOptions {
    theme: String,
    accent: String,
    session_id: String,
    has_project: bool,
    has_tabs: bool,
}

#[cfg(desktop)]
#[derive(Default)]
struct PreviewTabActionsPopupSession(Mutex<Option<String>>);

#[cfg(desktop)]
#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewTabActionsPopupClosed {
    session_id: String,
}

#[cfg(desktop)]
#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewTabActionsPopupSelected {
    session_id: String,
    action: String,
}

fn preview_tab_actions_options(
    theme: &str,
    accent: &str,
    session_id: String,
    has_project: bool,
    has_tabs: bool,
) -> PreviewTabActionsOptions {
    let theme = if theme == "light" { "light" } else { "dark" };
    let accent = match accent {
        "purple" | "warm" | "mono" | "teal" | "rose" | "coral" => accent,
        _ => "neutral",
    };
    PreviewTabActionsOptions {
        theme: theme.to_string(),
        accent: accent.to_string(),
        session_id,
        has_project,
        has_tabs,
    }
}

#[cfg(desktop)]
#[tauri::command]
async fn preview_tab_actions_popup_open(
    app: AppHandle,
    session: State<'_, PreviewTabActionsPopupSession>,
    // The main app uses a child webview, whose command context exposes a Window rather than a WebviewWindow.
    window: tauri::Window,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    theme: String,
    accent: String,
    session_id: String,
    has_project: bool,
    has_tabs: bool,
) -> Result<(), String> {
    if !x.is_finite()
        || !y.is_finite()
        || !width.is_finite()
        || !height.is_finite()
        || width <= 0.0
        || height <= 0.0
        || width > 500.0
        || height > 500.0
    {
        return Err("Invalid preview tab actions popup bounds".into());
    }
    let options =
        preview_tab_actions_options(&theme, &accent, session_id.clone(), has_project, has_tabs);
    // These bounds come from the invoking webview's DOM, so use its window as the coordinate origin.
    let scale = window.scale_factor().map_err(|error| error.to_string())?;
    let origin = window.inner_position().map_err(|error| error.to_string())?;
    let physical = PhysicalPosition::new(
        origin.x + (x * scale).round() as i32,
        origin.y + (y * scale).round() as i32,
    );
    let popup_url = format!(
        "index.html?previewTabActionsPopup=1&theme={}&accent={}&sessionId={}&hasProject={}&hasTabs={}",
        options.theme, options.accent, options.session_id, options.has_project, options.has_tabs,
    );
    let popup = if let Some(popup) = app.get_webview_window(PREVIEW_TAB_ACTIONS_POPUP) {
        popup
            .set_position(physical)
            .map_err(|error| error.to_string())?;
        popup
            .set_size(LogicalSize::new(width, height))
            .map_err(|error| error.to_string())?;
        popup
    } else {
        let parent = app.get_webview_window("main").ok_or_else(|| {
            "Main window is unavailable for preview tab actions popup".to_string()
        })?;
        let popup_builder = tauri::WebviewWindowBuilder::new(
            &app,
            PREVIEW_TAB_ACTIONS_POPUP,
            WebviewUrl::App(popup_url.into()),
        )
        .parent(&parent)
        .map_err(|error| error.to_string())?
        .title("Preview actions")
        .position(physical.x as f64 / scale, physical.y as f64 / scale)
        .inner_size(width, height)
        .decorations(false)
        .shadow(false)
        .skip_taskbar(true)
        .resizable(false)
        .focused(true)
        .visible(false);
        #[cfg(not(target_os = "macos"))]
        let popup_builder = popup_builder.transparent(true);
        let popup = popup_builder.build().map_err(|error| error.to_string())?;
        popup
    };
    *session.0.lock().map_err(|error| error.to_string())? = Some(session_id.clone());
    let _ = app.emit_to(
        PREVIEW_TAB_ACTIONS_POPUP,
        "preview-tab-actions-options",
        options,
    );
    if let Err(error) = popup.show().and_then(|()| popup.set_focus()) {
        if let Ok(mut active_session) = session.0.lock() {
            if active_session
                .as_ref()
                .is_some_and(|active| active == &session_id)
            {
                *active_session = None;
            }
        }
        return Err(error.to_string());
    }
    Ok(())
}

#[cfg(desktop)]
#[tauri::command]
async fn preview_tab_actions_popup_close(
    app: AppHandle,
    session: State<'_, PreviewTabActionsPopupSession>,
    session_id: String,
) -> Result<(), String> {
    let is_current = session
        .0
        .lock()
        .map_err(|error| error.to_string())?
        .as_ref()
        .is_some_and(|active| active == &session_id);
    if !is_current {
        return Ok(());
    }
    if let Some(popup) = app.get_webview_window(PREVIEW_TAB_ACTIONS_POPUP) {
        popup.hide().map_err(|error| error.to_string())?;
    }
    let mut active_session = session.0.lock().map_err(|error| error.to_string())?;
    if active_session
        .as_ref()
        .is_some_and(|active| active == &session_id)
    {
        *active_session = None;
        drop(active_session);
        let _ = app.emit_to(
            "main",
            "preview-tab-actions-closed",
            PreviewTabActionsPopupClosed { session_id },
        );
    }
    Ok(())
}

#[cfg(desktop)]
#[tauri::command]
async fn preview_tab_actions_popup_select(
    app: AppHandle,
    session: State<'_, PreviewTabActionsPopupSession>,
    session_id: String,
    action: String,
) -> Result<(), String> {
    if !matches!(
        action.as_str(),
        "open-web" | "open-terminal" | "new-canvas" | "close-all"
    ) {
        return Err("Invalid preview tab action".into());
    }
    let mut active_session = session.0.lock().map_err(|error| error.to_string())?;
    if !active_session
        .as_ref()
        .is_some_and(|active| active == &session_id)
    {
        return Ok(());
    }
    *active_session = None;
    drop(active_session);
    if let Some(popup) = app.get_webview_window(PREVIEW_TAB_ACTIONS_POPUP) {
        let _ = popup.hide();
    }
    app.emit_to(
        "main",
        "preview-tab-actions-selected",
        PreviewTabActionsPopupSelected { session_id, action },
    )
    .map_err(|error| error.to_string())
}

#[derive(Default)]
struct RuntimeSidecar(Mutex<Option<CommandChild>>);

#[derive(Default)]
struct RuntimeStartupState(Mutex<RuntimeStartupInfo>);

#[derive(Default)]
struct RuntimeStartupInfo {
    error_lines: Vec<String>,
    terminated: Option<String>,
}

fn runtime_data_root() -> Result<std::path::PathBuf, String> {
    #[cfg(debug_assertions)]
    {
        if let Some(configured) = std::env::var_os(env_name("DATA_DIR")) {
            return Ok(std::path::PathBuf::from(configured));
        }
        let home = std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map(std::path::PathBuf::from)
            .ok_or_else(|| "Unable to resolve the user home directory".to_string())?;
        return Ok(home.join(format!("{}-dev", product().paths.data_dir_name)));
    }

    #[cfg(not(debug_assertions))]
    {
        let home = std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map(std::path::PathBuf::from)
            .ok_or_else(|| "Unable to resolve the user home directory".to_string())?;
        Ok(home_data_dir(&home))
    }
}

#[tauri::command]
fn expected_runtime_data_root() -> Result<String, String> {
    let root = runtime_data_root()?;
    Ok(root.to_string_lossy().into_owned())
}

#[tauri::command]
fn runtime_startup_failure(state: State<'_, RuntimeStartupState>) -> Option<String> {
    let status = state.0.lock().ok()?;
    let terminated = status.terminated.as_ref()?;
    let errors = status.error_lines.join("\n");
    Some(if errors.is_empty() {
        terminated.clone()
    } else {
        format!("{errors}\n{terminated}")
    })
}

#[cfg(not(debug_assertions))]
fn is_runtime_startup_error(line: &str) -> bool {
    line.contains("Traceback (most recent call last):")
        || line.contains("RuntimeError:")
        || line.contains("ERROR:")
        || line.contains("Failed to execute script")
        || line.contains("error while attempting to bind")
}

fn desktop_log_root() -> Option<std::path::PathBuf> {
    if let Ok(configured) = std::env::var(env_name("LOG_DIR")) {
        if !configured.trim().is_empty() {
            return Some(std::path::PathBuf::from(configured));
        }
    }
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(std::path::PathBuf::from)?;
    Some(home_data_dir(&home).join("logs"))
}

fn desktop_log_targets() -> Vec<tauri_plugin_log::Target> {
    let mut targets = vec![tauri_plugin_log::Target::new(
        tauri_plugin_log::TargetKind::Stdout,
    )];
    if let Some(path) = desktop_log_root() {
        targets.push(tauri_plugin_log::Target::new(
            tauri_plugin_log::TargetKind::Folder {
                path,
                file_name: Some(product().paths.log_file_name.clone()),
            },
        ));
    }
    targets
}

#[cfg(not(debug_assertions))]
fn write_sidecar_log(
    file: &mut Option<std::fs::File>,
    started: std::time::Instant,
    stream: &str,
    text: &str,
) {
    use std::io::Write;
    if let Some(file) = file {
        let _ = writeln!(
            file,
            "[+{:.1}s] [{}] {}",
            started.elapsed().as_secs_f32(),
            stream,
            text
        );
    }
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewWebviewNavigation {
    label: String,
    url: String,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct PreviewWebviewTitle {
    label: String,
    title: String,
}

fn validate_preview_label(label: &str) -> Result<(), String> {
    if label.starts_with(PREVIEW_WEBVIEW_PREFIX)
        && label.chars().all(|character| {
            character.is_ascii_lowercase() || character.is_ascii_digit() || character == '-'
        })
    {
        Ok(())
    } else {
        Err("Invalid preview webview label".into())
    }
}

fn parse_preview_url(value: &str) -> Result<tauri::Url, String> {
    let url = tauri::Url::parse(value)
        .map_err(|_| "Preview pages must use an absolute HTTP or HTTPS URL".to_string())?;
    if is_allowed_preview_url(&url) {
        Ok(url)
    } else {
        Err("Preview pages must use an absolute HTTP or HTTPS URL".into())
    }
}

fn is_allowed_preview_url(url: &tauri::Url) -> bool {
    matches!(url.scheme(), "http" | "https") && url.host_str().is_some()
}

fn preview_webview(
    app: &AppHandle,
    registry: &PreviewWebviewRegistry,
    label: &str,
) -> Result<tauri::Webview, String> {
    validate_preview_label(label)?;
    let mut state = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if let Some(webview) = state.webviews.get(label) {
        return Ok(webview.clone());
    }

    // Child webviews are not resolved by AppHandle::get_webview on every runtime.
    let main_window = app
        .get_window("main")
        .ok_or_else(|| "Main window is unavailable".to_string())?;
    let webview = main_window
        .webviews()
        .into_iter()
        .find(|candidate| candidate.label() == label)
        .ok_or_else(|| "Preview webview is no longer available".to_string())?;
    state.webviews.insert(label.to_string(), webview.clone());
    Ok(webview)
}

#[tauri::command]
async fn preview_webview_create(
    app: AppHandle,
    registry: State<'_, PreviewWebviewRegistry>,
    label: String,
    url: String,
) -> Result<(), String> {
    validate_preview_label(&label)?;
    let url = parse_preview_url(&url)?;
    let mut state = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if state.webviews.contains_key(&label) {
        return Ok(());
    }
    let main_window = app
        .get_window("main")
        .ok_or_else(|| "Main window is unavailable".to_string())?;
    if let Some(webview) = main_window
        .webviews()
        .into_iter()
        .find(|candidate| candidate.label() == label)
    {
        state.webviews.insert(label, webview);
        return Ok(());
    }
    if state.webviews.len() >= MAX_PREVIEW_WEBVIEWS {
        return Err("Too many preview webviews are open".into());
    }
    let navigation_app = app.clone();
    let navigation_label = label.clone();
    let popup_app = app.clone();
    let popup_label = label.clone();
    let title_app = app.clone();
    let title_label = label.clone();
    let page_load_started = Arc::new(Mutex::new(None::<Instant>));
    let page_load_started_callback = page_load_started.clone();
    let builder = WebviewBuilder::new(&label, WebviewUrl::External(url))
        .initialization_script(PREVIEW_LINK_INTERCEPTOR)
        .on_navigation(is_allowed_preview_url)
        .on_page_load(move |_, payload| {
            if matches!(payload.event(), PageLoadEvent::Started) {
                if let Ok(mut started) = page_load_started_callback.lock() {
                    *started = Some(Instant::now());
                }
            } else if matches!(payload.event(), PageLoadEvent::Finished) {
                let elapsed_ms = page_load_started_callback
                    .lock()
                    .ok()
                    .and_then(|mut started| started.take())
                    .map(|started| started.elapsed().as_millis())
                    .unwrap_or_default();
                log::info!(
                    "Preview webview page load finished: label={}, url={}, elapsed_ms={}",
                    navigation_label,
                    payload.url(),
                    elapsed_ms
                );
                let _ = navigation_app.emit_to(
                    "main",
                    "preview-webview-navigation",
                    PreviewWebviewNavigation {
                        label: navigation_label.clone(),
                        url: payload.url().to_string(),
                    },
                );
            }
        })
        .on_new_window(move |target, _| {
            if is_allowed_preview_url(&target) {
                let _ = popup_app.emit_to(
                    "main",
                    "preview-webview-open-request",
                    PreviewWebviewNavigation {
                        label: popup_label.clone(),
                        url: target.to_string(),
                    },
                );
            }
            tauri::webview::NewWindowResponse::Deny
        })
        .on_document_title_changed(move |_, title| {
            let _ = title_app.emit_to(
                "main",
                "preview-webview-title",
                PreviewWebviewTitle {
                    label: title_label.clone(),
                    title,
                },
            );
        });
    let webview = main_window
        .add_child(
            builder,
            LogicalPosition::new(PARKED_PREVIEW_COORDINATE, PARKED_PREVIEW_COORDINATE),
            LogicalSize::new(1.0, 1.0),
        )
        .map_err(|error| error.to_string())?;
    state.webviews.insert(label, webview);
    Ok(())
}

#[tauri::command]
async fn preview_webview_layout(
    app: AppHandle,
    registry: State<'_, PreviewWebviewRegistry>,
    label: String,
    x: f64,
    y: f64,
    width: f64,
    height: f64,
    visible: bool,
    zoom: f64,
    epoch: u64,
    viewport_height: f64,
) -> Result<(), String> {
    if !x.is_finite()
        || !y.is_finite()
        || !width.is_finite()
        || !height.is_finite()
        || !zoom.is_finite()
        || width <= 0.0
        || height <= 0.0
        || !(0.5..=2.0).contains(&zoom)
    {
        return Err("Invalid preview webview layout".into());
    }
    validate_preview_label(&label)?;
    let mut state = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if epoch < state.latest_layout_epoch {
        return Ok(());
    }
    state.latest_layout_epoch = epoch;
    let webview = state
        .webviews
        .get(&label)
        .cloned()
        .ok_or_else(|| "Preview webview is no longer available".to_string())?;

    // On macOS the content view extends under the title bar (fullsize content
    // view), so `window.inner_size()` (e.g. 801pt) is taller than the webview's
    // viewport that `getBoundingClientRect()` is measured against (e.g. 773pt).
    // wry flips y against the content-view height, which would lift the child
    // webview up by the title-bar height and overlap the address bar. Compensate
    // the incoming y by that difference.
    #[cfg(target_os = "macos")]
    let y = {
        let mut adjusted = y;
        if viewport_height > 0.0 {
            if let Some(window) = app.get_window("main") {
                let scale = window.scale_factor().unwrap_or(1.0);
                let inner_height = window.inner_size().unwrap_or_default().height as f64 / scale;
                let offset = inner_height - viewport_height;
                if offset > 0.0 && offset < 200.0 {
                    adjusted += offset;
                }
            }
        }
        adjusted
    };

    #[cfg(not(target_os = "macos"))]
    let y = y;

    let previous_active = if visible {
        state
            .active_label
            .replace(label.clone())
            .filter(|active_label| active_label != &label)
            .and_then(|active_label| state.webviews.get(&active_label).cloned())
    } else {
        if state.active_label.as_deref() == Some(label.as_str()) {
            state.active_label = None;
        }
        None
    };

    if let Some(previous_active) = previous_active {
        previous_active
            .hide()
            .map_err(|error| error.to_string())?;
    }

    if visible {
        webview
            .set_bounds(Rect {
                position: LogicalPosition::new(x, y).into(),
                size: LogicalSize::new(width, height).into(),
            })
            .map_err(|error| error.to_string())?;
        webview.set_zoom(zoom).map_err(|error| error.to_string())?;
        webview.show().map_err(|error| error.to_string())
    } else {
        webview
            .hide()
            .map_err(|error| error.to_string())
    }
}

#[tauri::command]
async fn preview_webview_navigate(
    app: AppHandle,
    registry: State<'_, PreviewWebviewRegistry>,
    label: String,
    url: String,
) -> Result<(), String> {
    let webview = preview_webview(&app, &registry, &label)?;
    webview
        .navigate(parse_preview_url(&url)?)
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn preview_webview_reload(
    app: AppHandle,
    registry: State<'_, PreviewWebviewRegistry>,
    label: String,
) -> Result<(), String> {
    preview_webview(&app, &registry, &label)?
        .reload()
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn preview_webview_close_all(
    registry: State<'_, PreviewWebviewRegistry>,
) -> Result<(), String> {
    let webviews = {
        let mut state = registry
            .0
            .lock()
            .map_err(|_| "Preview webview registry is unavailable".to_string())?;
        state.active_label = None;
        state.latest_layout_epoch = 0;
        state
            .webviews
            .drain()
            .map(|(_, webview)| webview)
            .collect::<Vec<_>>()
    };
    for webview in webviews {
        webview.close().map_err(|error| error.to_string())?;
    }
    Ok(())
}

#[tauri::command]
async fn preview_webview_close(
    registry: State<'_, PreviewWebviewRegistry>,
    label: String,
) -> Result<(), String> {
    validate_preview_label(&label)?;
    let mut state = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if let Some(webview) = state.webviews.get(&label) {
        webview.close().map_err(|error| error.to_string())?;
        state.webviews.remove(&label);
        if state.active_label.as_deref() == Some(label.as_str()) {
            state.active_label = None;
        }
    }
    Ok(())
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct UpdateCheckInfo {
    available: bool,
    version: Option<String>,
    current_version: Option<String>,
    body: Option<String>,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct DownloadProgress {
    downloaded: usize,
    total: Option<u64>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct UpdateDownloaded {
    version: String,
    body: Option<String>,
}

#[derive(Default)]
struct DownloadedUpdate(Mutex<UpdateOperationState>);

#[derive(Default)]
struct UpdateOperationState {
    busy: bool,
}

struct UpdateOperation<'a> {
    owner: &'a DownloadedUpdate,
}

impl Drop for UpdateOperation<'_> {
    fn drop(&mut self) {
        if let Ok(mut state) = self.owner.0.lock() {
            state.busy = false;
        }
    }
}

impl DownloadedUpdate {
    fn is_busy(&self) -> Result<bool, String> {
        self.0
            .lock()
            .map(|state| state.busy)
            .map_err(|_| "Update store is unavailable".to_string())
    }

    fn begin_operation(&self) -> Result<UpdateOperation<'_>, String> {
        let mut state = self
            .0
            .lock()
            .map_err(|_| "Update store is unavailable".to_string())?;
        if state.busy {
            return Err("Another update operation is already in progress".to_string());
        }
        state.busy = true;
        Ok(UpdateOperation { owner: self })
    }
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase")]
struct PendingUpdateMetadata {
    version: String,
    url: String,
    body: Option<String>,
    bytes: u64,
    sha256: String,
}

struct PendingUpdateFiles {
    archive: PathBuf,
    metadata: PathBuf,
}

fn pending_update_files(app: &AppHandle) -> Result<PendingUpdateFiles, String> {
    let directory = app
        .path()
        .app_data_dir()
        .map_err(|error| format!("Unable to resolve the application data directory for updates: {error}"))?
        .join("updates");
    Ok(PendingUpdateFiles {
        archive: directory.join("pending-update.bin"),
        metadata: directory.join("pending-update.json"),
    })
}

fn remove_pending_update(files: &PendingUpdateFiles) -> Result<(), String> {
    for path in [&files.archive, &files.metadata] {
        if path.exists() {
            fs::remove_file(path).map_err(|error| error.to_string())?;
        }
    }
    Ok(())
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut digest = Sha256::new();
    digest.update(bytes);
    hex::encode(digest.finalize())
}

fn pending_update_bytes_valid(metadata: &PendingUpdateMetadata, bytes: &[u8]) -> bool {
    metadata.bytes == bytes.len() as u64 && metadata.sha256 == sha256_hex(bytes)
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let file_name = path
        .file_name()
        .and_then(|value| value.to_str())
        .ok_or_else(|| "Unable to resolve update file name".to_string())?;
    let temporary = path.with_file_name(format!("{file_name}.tmp"));
    if temporary.exists() {
        fs::remove_file(&temporary).map_err(|error| error.to_string())?;
    }
    let mut file = fs::File::create(&temporary).map_err(|error| error.to_string())?;
    file.write_all(bytes).map_err(|error| error.to_string())?;
    file.sync_all().map_err(|error| error.to_string())?;
    if path.exists() {
        fs::remove_file(path).map_err(|error| error.to_string())?;
    }
    fs::rename(temporary, path).map_err(|error| error.to_string())
}

fn stage_pending_update(
    app: &AppHandle,
    version: String,
    url: String,
    body: Option<String>,
    bytes: &[u8],
) -> Result<(), String> {
    let files = pending_update_files(app)?;
    let directory = files
        .archive
        .parent()
        .ok_or_else(|| "Unable to resolve update storage directory".to_string())?;
    fs::create_dir_all(directory).map_err(|error| {
        format!("Unable to create update storage directory {}: {error}", directory.display())
    })?;
    let metadata = PendingUpdateMetadata {
        version,
        url,
        body,
        bytes: bytes.len() as u64,
        sha256: sha256_hex(bytes),
    };
    write_atomic(&files.archive, bytes).map_err(|error| {
        format!("Unable to save the downloaded update to {}: {error}", files.archive.display())
    })?;
    let serialized = serde_json::to_vec_pretty(&metadata).map_err(|error| error.to_string())?;
    write_atomic(&files.metadata, &serialized).map_err(|error| {
        format!("Unable to save update metadata to {}: {error}", files.metadata.display())
    })?;
    Ok(())
}

fn read_pending_update(app: &AppHandle) -> Result<Option<(PendingUpdateMetadata, PathBuf)>, String> {
    let files = pending_update_files(app)?;
    if !files.archive.exists() && !files.metadata.exists() {
        return Ok(None);
    }
    if !files.archive.exists() || !files.metadata.exists() {
        remove_pending_update(&files)?;
        return Ok(None);
    }
    let metadata_bytes = fs::read(&files.metadata).map_err(|error| error.to_string())?;
    let metadata: PendingUpdateMetadata = match serde_json::from_slice(&metadata_bytes) {
        Ok(metadata) => metadata,
        Err(error) => {
            remove_pending_update(&files)?;
            return Err(format!("Invalid pending update metadata: {error}"));
        }
    };
    let bytes = fs::read(&files.archive).map_err(|error| error.to_string())?;
    let valid = !metadata.version.trim().is_empty()
        && !metadata.url.trim().is_empty()
        && pending_update_bytes_valid(&metadata, &bytes);
    if !valid {
        remove_pending_update(&files)?;
        return Err("Pending update archive failed validation".to_string());
    }
    let current = semver::Version::parse(&app.package_info().version.to_string())
        .map_err(|error| format!("Invalid current application version: {error}"))?;
    let staged = match semver::Version::parse(&metadata.version) {
        Ok(version) => version,
        Err(error) => {
            remove_pending_update(&files)?;
            return Err(format!("Invalid pending update version: {error}"));
        }
    };
    if staged <= current {
        remove_pending_update(&files)?;
        return Ok(None);
    }
    Ok(Some((metadata, files.archive)))
}

#[tauri::command]
fn get_pending_update(
    app: AppHandle,
    state: State<'_, DownloadedUpdate>,
) -> Result<Option<UpdateDownloaded>, String> {
    if state.is_busy()? {
        return Ok(None);
    }
    Ok(read_pending_update(&app)?.map(|(metadata, _)| UpdateDownloaded {
        version: metadata.version,
        body: metadata.body,
    }))
}

fn prepare_for_update_exit(app: &AppHandle) {
    stop_runtime_sidecar(app);

    // The Windows installer replaces hyperagent.exe after this process exits. Give the
    // sidecar and Tauri child processes a bounded window to release inherited
    // handles before the updater invokes the installer.
    #[cfg(target_os = "windows")]
    std::thread::sleep(std::time::Duration::from_millis(750));
}

fn build_updater(app: &AppHandle, url: &str) -> Result<tauri_plugin_updater::Updater, String> {
    if cfg!(debug_assertions) {
        return Err("Updates are disabled in development builds".to_string());
    }
    let parsed = tauri::Url::parse(url).map_err(|error| format!("Invalid update URL: {error}"))?;
    let app_for_exit = app.clone();
    app.updater_builder()
        .endpoints(vec![parsed])
        .map_err(|error| error.to_string())?
        .on_before_exit(move || prepare_for_update_exit(&app_for_exit))
        .build()
        .map_err(|error| error.to_string())
}

fn configured_update_endpoint(updater_config: &serde_json::Value) -> Option<&str> {
    updater_config
        .get("endpoints")?
        .as_array()?
        .first()?
        .as_str()
}

#[tauri::command]
fn get_default_update_url(app: AppHandle) -> Result<String, String> {
    let updater_config = app
        .config()
        .plugins
        .0
        .get("updater")
        .ok_or_else(|| "No updater configuration is available".to_string())?;
    configured_update_endpoint(updater_config)
        .map(str::to_owned)
        .ok_or_else(|| "No updater endpoint is configured".to_string())
}

#[tauri::command]
async fn check_update(app: AppHandle, url: String) -> Result<UpdateCheckInfo, String> {
    let updater = build_updater(&app, &url)?;
    match updater.check().await {
        Ok(Some(update)) => Ok(UpdateCheckInfo {
            available: true,
            version: Some(update.version.clone()),
            current_version: Some(update.current_version.clone()),
            body: update.body.clone(),
        }),
        Ok(None) => Ok(UpdateCheckInfo {
            available: false,
            version: None,
            current_version: None,
            body: None,
        }),
        Err(error) => Err(error.to_string()),
    }
}

#[tauri::command]
async fn download_update(
    app: AppHandle,
    url: String,
    state: State<'_, DownloadedUpdate>,
) -> Result<String, String> {
    let _operation = state.begin_operation()?;
    let updater = build_updater(&app, &url)?;
    let update = updater
        .check()
        .await
        .map_err(|error| error.to_string())?
        .ok_or_else(|| "No update available".to_string())?;
    let version = update.version.clone();
    let body = update.body.clone();
    let emit_app = app.clone();
    let mut downloaded = 0usize;
    let bytes = update
        .download(
            move |chunk_len, content_length| {
                downloaded += chunk_len;
                let _ = emit_app.emit(
                    "update-download-progress",
                    DownloadProgress {
                        downloaded,
                        total: content_length,
                    },
                );
            },
            || {},
        )
        .await
        .map_err(|error| error.to_string())?;
    stage_pending_update(&app, version.clone(), url.trim().to_string(), body.clone(), &bytes)?;
    app.emit(
        "update-downloaded",
        UpdateDownloaded {
            version,
            body,
        },
    )
    .map_err(|error| error.to_string())?;
    Ok("downloaded".to_string())
}

async fn install_pending_update(app: AppHandle) -> Result<(), String> {
    let state = app.state::<DownloadedUpdate>();
    let _operation = state.begin_operation()?;
    let (metadata, archive) = read_pending_update(&app)?
        .ok_or_else(|| "No update has been downloaded".to_string())?;
    let updater = build_updater(&app, &metadata.url)?;
    let update = match updater.check().await.map_err(|error| error.to_string())? {
        Some(update) => update,
        None => {
            let files = pending_update_files(&app)?;
            remove_pending_update(&files)?;
            return Err("No update available".to_string());
        }
    };
    if update.version != metadata.version {
        let files = pending_update_files(&app)?;
        remove_pending_update(&files)?;
        return Err(format!(
            "Downloaded update version {} does not match the available version {}",
            metadata.version, update.version
        ));
    }
    let bytes = fs::read(&archive).map_err(|error| error.to_string())?;
    if !pending_update_bytes_valid(&metadata, &bytes) {
        return Err("Pending update archive failed validation".to_string());
    }
    update.install(bytes).map_err(|error| error.to_string())?;
    let files = pending_update_files(&app)?;
    remove_pending_update(&files)
}

#[tauri::command]
async fn install_downloaded(app: AppHandle) -> Result<(), String> {
    install_pending_update(app).await
}

#[tauri::command]
async fn export_json_file(app: AppHandle, file_name: String, title: String, content: String) -> Result<bool, String> {
    let path = tauri::async_runtime::spawn_blocking(move || app.dialog()
        .file()
        .set_file_name(file_name)
        .add_filter("JSON files", &["json"])
        .set_title(title)
        .blocking_save_file())
        .await
        .map_err(|error| format!("Unable to open the export dialog: {error}"))?;
    let Some(path) = path else { return Ok(false); };
    let path = path.into_path().map_err(|error| format!("Invalid export destination: {error}"))?;
    fs::write(path, content).map_err(|error| format!("Unable to write export file: {error}"))?;
    Ok(true)
}

#[tauri::command]
async fn save_preview_file(app: AppHandle, file_name: String, file_data: Vec<u8>, title: String) -> Result<Option<String>, String> {
    if file_name.is_empty()
        || file_name.len() > 255
        || std::path::Path::new(&file_name).file_name().and_then(|name| name.to_str()) != Some(file_name.as_str())
        || file_data.is_empty()
        || file_data.len() > 128 * 1024 * 1024
    {
        return Err("Invalid preview file".to_string());
    }
    let extension = std::path::Path::new(&file_name)
        .extension()
        .and_then(|value| value.to_str())
        .filter(|value| !value.is_empty() && value.len() <= 16 && value.chars().all(|character| character.is_ascii_alphanumeric()))
        .map(str::to_owned);
    let selected_path = tauri::async_runtime::spawn_blocking(move || {
        let mut dialog = app.dialog().file().set_file_name(file_name).set_title(title);
        if let Some(extension) = extension.as_deref() {
            dialog = dialog.add_filter("File", &[extension]);
        }
        dialog.blocking_save_file()
    })
    .await
    .map_err(|error| format!("Unable to open the save dialog: {error}"))?;
    let Some(selected_path) = selected_path else { return Ok(None); };
    let path = selected_path.into_path().map_err(|error| format!("Invalid save destination: {error}"))?;
    fs::write(&path, file_data).map_err(|error| format!("Unable to save preview file: {error}"))?;
    Ok(Some(path.to_string_lossy().into_owned()))
}

fn stop_runtime_sidecar(app: &AppHandle) {
    if let Ok(mut sidecar) = app.state::<RuntimeSidecar>().0.lock() {
        if let Some(child) = sidecar.take() {
            kill_sidecar_tree(child);
        }
    }
}

fn kill_sidecar_tree(child: tauri_plugin_shell::process::CommandChild) {
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // PyInstaller --onefile runs a bootloader parent plus the real
        // service child. child.kill() only terminates the bootloader, so
        // terminate the whole process tree to stop the runtime.
        let pid = child.pid();
        let _ = std::process::Command::new("taskkill")
            .args(["/PID", &pid.to_string(), "/T", "/F"])
            .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
            .output();
    }

    #[cfg(not(target_os = "windows"))]
    {
        // PyInstaller --onefile spawns a bootloader that forks the real
        // service child. child.kill() only terminates the bootloader, which
        // orphans the service; the orphan keeps holding the runtime port and
        // makes the next launch fail to bind (address already in use), surfacing
        // as "本地运行时不可用：Load failed". Kill descendants first, then the
        // direct child.
        let pid = child.pid();
        let _ = std::process::Command::new("pkill")
            .args(["-P", &pid.to_string()])
            .output();
        let _ = child.kill();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    configure_webview2_loopback_resolution();
    let builder = tauri::Builder::default();
    #[cfg(desktop)]
    let builder = builder.plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
        show_main_window(app);
    }));

    let builder = builder
        .manage(PreviewWebviewRegistry::default())
        .manage(RuntimeSidecar::default())
        .manage(RuntimeStartupState::default())
        .manage(DownloadedUpdate::default());
    #[cfg(desktop)]
    let builder = media::register(builder).manage(TerminalSessions::default());
    #[cfg(desktop)]
    let builder = builder.manage(PreviewTabActionsPopupSession::default());

    builder
        .plugin(
            tauri_plugin_log::Builder::new()
                .level(log::LevelFilter::Info)
                .targets(desktop_log_targets())
                .build(),
        )
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            #[cfg(desktop)]
            media::open_media,
            #[cfg(desktop)]
            media::read_small_media,
            #[cfg(desktop)]
            media::close_media,
            #[cfg(desktop)]
            terminal_start,
            #[cfg(any(windows, target_os = "macos"))]
            read_clipboard_file_paths,
            #[cfg(any(windows, target_os = "macos"))]
            copy_clipboard_files_to_directory,
            #[cfg(desktop)]
            terminal_write,
            #[cfg(desktop)]
            terminal_resize,
            #[cfg(desktop)]
            terminal_stop,
            #[cfg(desktop)]
            preview_tab_actions_popup_open,
            #[cfg(desktop)]
            preview_tab_actions_popup_close,
            #[cfg(desktop)]
            preview_tab_actions_popup_select,
            preview_webview_create,
            preview_webview_layout,
            preview_webview_navigate,
            preview_webview_reload,
            preview_webview_close_all,
            preview_webview_close,
            get_default_update_url,
            check_update,
            get_pending_update,
            download_update,
            install_downloaded,
            export_json_file,
            save_preview_file,
            get_close_behavior,
            set_close_behavior,
            is_tray_supported,
            expected_runtime_data_root,
            runtime_startup_failure,
        ])
        .on_window_event(|window, event| {
            #[cfg(desktop)]
            if window.label() == PREVIEW_TAB_ACTIONS_POPUP {
                if let tauri::WindowEvent::Focused(false) = event {
                    let still_visible = window.is_visible().unwrap_or(false);
                    let has_focus = window.is_focused().unwrap_or(false);
                    if still_visible && !has_focus {
                        if let Some(session_id) = window
                            .state::<PreviewTabActionsPopupSession>()
                            .0
                            .lock()
                            .ok()
                            .and_then(|mut active| active.take())
                        {
                            let _ = window.hide();
                            let _ = window.app_handle().emit_to(
                                "main",
                                "preview-tab-actions-closed",
                                PreviewTabActionsPopupClosed { session_id },
                            );
                        }
                    }
                }
                return;
            }
            #[cfg(any(target_os = "windows", target_os = "macos"))]
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if IS_QUITTING.load(Ordering::SeqCst) {
                    return;
                }
                match read_close_behavior(window.app_handle()) {
                    CloseBehavior::Ask => {
                        api.prevent_close();
                        let _ = window.emit("desktop-close-requested", ());
                    }
                    CloseBehavior::MinimizeToTray => {
                        api.prevent_close();
                        let _ = window.minimize();
                    }
                    CloseBehavior::Quit => request_app_exit(window.app_handle()),
                }
            }
        })
        .setup(|app| {
            #[cfg(any(target_os = "windows", target_os = "macos"))]
            build_system_tray(app)?;

            #[cfg(not(debug_assertions))]
            {
                let data_root = runtime_data_root()?;
                let log_root = data_root.join("logs");
                let clamav_db_root = data_root.join("runtime").join("clamav-db");
                let clamav_resource_root = app.path().resource_dir()
                    .map_err(|error| error.to_string())?
                    .join("clamav");
                std::fs::create_dir_all(&log_root)?;
                std::fs::create_dir_all(&clamav_db_root)?;
                let sidecar_log = std::fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .open(log_root.join("runtime-sidecar.log"))
                    .ok();
                let sidecar_started = std::time::Instant::now();
                let (mut events, child) = app
                    .shell()
                    .sidecar(&product().runtime.sidecar_name)
                    .map_err(|error| error.to_string())?
                    .env(env_name("DATA_DIR"), data_root.to_string_lossy().to_string())
                    .env(env_name("LOG_DIR"), log_root.to_string_lossy().to_string())
                    .env(env_name("CLAMAV_DIR"), clamav_resource_root.to_string_lossy().to_string())
                    .env(env_name("CLAMAV_DB_DIR"), clamav_db_root.to_string_lossy().to_string())
                    .env(
                        env_name("RUNTIME_PORT"),
                        product().ports.installed_runtime.to_string(),
                    )
                    .spawn()
                    .map_err(|error| error.to_string())?;
                if let Ok(mut sidecar) = app.state::<RuntimeSidecar>().0.lock() {
                    *sidecar = Some(child);
                }
                if let Ok(mut status) = app.state::<RuntimeStartupState>().0.lock() {
                    *status = RuntimeStartupInfo::default();
                }
                let startup_state_app = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    let mut sidecar_log = sidecar_log;
                    while let Some(event) = events.recv().await {
                        match event {
                            CommandEvent::Stdout(line) => {
                                let text = String::from_utf8_lossy(&line);
                                log::info!("Runtime: {}", text);
                                write_sidecar_log(&mut sidecar_log, sidecar_started, "stdout", &text);
                            }
                            CommandEvent::Stderr(line) => {
                                let text = String::from_utf8_lossy(&line);
                                log::warn!("Runtime: {}", text);
                                write_sidecar_log(&mut sidecar_log, sidecar_started, "stderr", &text);
                                if is_runtime_startup_error(&text) {
                                    if let Ok(mut status) =
                                        startup_state_app.state::<RuntimeStartupState>().0.lock()
                                    {
                                        if status.error_lines.len() == 12 {
                                            status.error_lines.remove(0);
                                        }
                                        status.error_lines.push(
                                            text.trim().chars().take(1200).collect(),
                                        );
                                    }
                                }
                            }
                            CommandEvent::Error(error) => {
                                log::error!("Runtime error: {error}");
                                write_sidecar_log(&mut sidecar_log, sidecar_started, "error", &error);
                                if let Ok(mut status) =
                                    startup_state_app.state::<RuntimeStartupState>().0.lock()
                                {
                                    status.error_lines.push(error.chars().take(1200).collect());
                                }
                            }
                            CommandEvent::Terminated(payload) => {
                                log::info!("Runtime terminated: {:?}", payload);
                                write_sidecar_log(
                                    &mut sidecar_log,
                                    sidecar_started,
                                    "terminated",
                                    &format!("{:?}", payload),
                                );
                                if let Ok(mut status) =
                                    startup_state_app.state::<RuntimeStartupState>().0.lock()
                                {
                                    status.terminated = Some(format!(
                                        "Runtime exited during startup (code {:?}, signal {:?})",
                                        payload.code, payload.signal
                                    ));
                                }
                                break;
                            }
                            _ => {}
                        }
                    }
                });
            }

            #[cfg(desktop)]
            if let Some(main_window) = app.get_webview_window("main") {
                main_window.set_icon(tauri::image::Image::from_bytes(include_bytes!(
                    "../icons/icon-dev.png"
                ))?)?;
            }

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run({
            let mut exit_update_attempted = false;
            move |app_handle, event| {
                if let tauri::RunEvent::ExitRequested { api, .. } = &event {
                    if !exit_update_attempted {
                        match read_pending_update(app_handle) {
                            Ok(Some(_)) => {
                                exit_update_attempted = true;
                                api.prevent_exit();
                                if let Err(error) = tauri::async_runtime::block_on(
                                    install_pending_update(app_handle.clone()),
                                ) {
                                    log::error!(
                                        "Automatic update installation on exit failed: {error}"
                                    );
                                }
                                app_handle.exit(0);
                                return;
                            }
                            Ok(None) => {}
                            Err(error) => {
                                log::error!("Unable to inspect pending update on exit: {error}");
                            }
                        }
                    }
                }
                if matches!(
                    event,
                    tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit
                ) {
                    stop_runtime_sidecar(app_handle);
                    #[cfg(desktop)]
                    stop_terminal_sessions(app_handle);
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(any(windows, target_os = "macos"))]
    #[test]
    fn clipboard_copy_preserves_names_and_rejects_directories() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let destination = root.join("工作 目录");
        std::fs::create_dir_all(&destination).unwrap();
        let names = ["说明 文件.txt", "100% #2.bin"];
        let paths = names.map(|name| root.join(name));
        for (i, source) in paths.iter().enumerate() {
            std::fs::write(source, [i as u8, 255]).unwrap();
        }
        let directory = destination.to_string_lossy().into_owned();
        assert_eq!(
            copy_clipboard_files_to_directory(paths.to_vec(), directory.clone()).unwrap(),
            names
        );
        for (i, name) in names.iter().enumerate() {
            assert_eq!(std::fs::read(destination.join(name)).unwrap(), [i as u8, 255]);
            assert!(paths[i].exists());
        }
        assert!(copy_clipboard_files_to_directory(vec![root.clone()], directory).is_err());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[cfg(any(windows, target_os = "macos"))]
    #[test]
    fn clipboard_copy_reports_conflicts_and_preserves_both_files() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let destination = root.join("destination");
        std::fs::create_dir_all(&destination).unwrap();
        std::fs::write(root.join("first.txt"), b"first").unwrap();
        std::fs::write(root.join("dup.txt"), b"replacement").unwrap();
        std::fs::write(destination.join("dup.txt"), b"original").unwrap();
        let result = copy_clipboard_files_to_directory(
            vec![root.join("first.txt"), root.join("dup.txt")],
            destination.to_string_lossy().into_owned(),
        );
        assert_eq!(result.unwrap_err(), "destination_exists");
        assert_eq!(std::fs::read(destination.join("first.txt")).unwrap(), b"first");
        assert_eq!(std::fs::read(destination.join("dup.txt")).unwrap(), b"original");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn windows_terminal_directory_removes_verbatim_path_prefixes() {
        assert_eq!(
            windows_terminal_directory(Path::new(r"\\?\G:\AITest")),
            r"G:\AITest"
        );
        assert_eq!(
            windows_terminal_directory(Path::new(r"\\?\UNC\server\share\project")),
            r"\\server\share\project"
        );
    }

    #[test]
    fn reads_architecture_specific_updater_endpoint_from_app_config() {
        let updater_config = serde_json::json!({
            "endpoints": ["https://updates.example.test/latest-darwin-aarch64.json"]
        });

        assert_eq!(
            configured_update_endpoint(&updater_config),
            Some("https://updates.example.test/latest-darwin-aarch64.json")
        );
    }

    fn parsed(value: &str) -> tauri::Url {
        tauri::Url::parse(value).expect("test URL should parse")
    }

    #[test]
    fn preview_url_policy_allows_http_and_https_pages() {
        assert!(is_allowed_preview_url(&parsed("https://example.com/path")));
        assert!(is_allowed_preview_url(&parsed("http://example.com/path")));
        assert!(is_allowed_preview_url(&parsed(
            "http://localhost:8865/preview"
        )));
    }

    #[test]
    fn preview_url_policy_rejects_active_schemes() {
        assert!(!is_allowed_preview_url(&parsed("javascript:alert(1)")));
        assert!(!is_allowed_preview_url(&parsed(
            "data:text/html,<script></script>"
        )));
    }

    #[test]
    fn hashes_pending_update_bytes() {
        assert_eq!(
            sha256_hex(b"hyperagent"),
            "53026c4a7f19632060f32db4af7c8d8e4fe21287315ef26dc5164b8750c3142c"
        );
    }

    #[test]
    fn packaged_runtime_uses_release_port() {
        assert_eq!(product().ports.installed_runtime, 8867);
    }

    #[test]
    fn rejects_tampered_pending_update_bytes() {
        let bytes = b"hyperagent";
        let metadata = PendingUpdateMetadata {
            version: "0.2.20".to_string(),
            url: "https://updates.example.test/latest.json".to_string(),
            body: None,
            bytes: bytes.len() as u64,
            sha256: sha256_hex(bytes),
        };
        assert!(pending_update_bytes_valid(&metadata, bytes));
        assert!(!pending_update_bytes_valid(&metadata, b"tampered"));
    }
}
