use std::{collections::HashMap, sync::Mutex};

use serde::Serialize;
use tauri::{
    webview::PageLoadEvent, AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, State,
    WebviewBuilder, WebviewUrl,
};

const PREVIEW_WEBVIEW_PREFIX: &str = "preview-";
const PREVIEW_LINK_INTERCEPTOR: &str = r#"
(() => {
  document.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!(event.target instanceof Element)) return;
    const anchor = event.target.closest("a[href]");
    if (!(anchor instanceof HTMLAnchorElement) || anchor.hasAttribute("download")) return;
    if (anchor.target && anchor.target.toLowerCase() !== "_self") return;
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
struct PreviewWebviewRegistry(Mutex<HashMap<String, tauri::Webview>>);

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
    if matches!(url.scheme(), "http" | "https") && url.host_str().is_some() {
        Ok(url)
    } else {
        Err("Preview pages must use an absolute HTTP or HTTPS URL".into())
    }
}

fn preview_webview(
    app: &AppHandle,
    registry: &PreviewWebviewRegistry,
    label: &str,
) -> Result<tauri::Webview, String> {
    validate_preview_label(label)?;
    let mut webviews = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if let Some(webview) = webviews.get(label) {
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
    webviews.insert(label.to_string(), webview.clone());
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
    let mut webviews = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if webviews.contains_key(&label) {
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
        webviews.insert(label, webview);
        return Ok(());
    }
    let navigation_app = app.clone();
    let navigation_label = label.clone();
    let popup_app = app.clone();
    let popup_label = label.clone();
    let title_app = app.clone();
    let title_label = label.clone();
    let builder = WebviewBuilder::new(&label, WebviewUrl::External(url))
        .initialization_script(PREVIEW_LINK_INTERCEPTOR)
        .on_navigation(|target| matches!(target.scheme(), "http" | "https"))
        .on_page_load(move |_, payload| {
            if matches!(payload.event(), PageLoadEvent::Finished) {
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
            if matches!(target.scheme(), "http" | "https") {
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
            LogicalPosition::new(0.0, 0.0),
            LogicalSize::new(1.0, 1.0),
        )
        .map_err(|error| error.to_string())?;
    webviews.insert(label, webview.clone());
    webview.hide().map_err(|error| error.to_string())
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
    let webview = preview_webview(&app, &registry, &label)?;
    webview
        .set_position(LogicalPosition::new(x, y))
        .map_err(|error| error.to_string())?;
    webview
        .set_size(LogicalSize::new(width, height))
        .map_err(|error| error.to_string())?;
    webview.set_zoom(zoom).map_err(|error| error.to_string())?;
    if visible {
        webview.show().map_err(|error| error.to_string())
    } else {
        webview.hide().map_err(|error| error.to_string())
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
        let mut webviews = registry
            .0
            .lock()
            .map_err(|_| "Preview webview registry is unavailable".to_string())?;
        webviews.drain().map(|(_, webview)| webview).collect::<Vec<_>>()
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
    let mut webviews = registry
        .0
        .lock()
        .map_err(|_| "Preview webview registry is unavailable".to_string())?;
    if let Some(webview) = webviews.get(&label) {
        webview.close().map_err(|error| error.to_string())?;
        webviews.remove(&label);
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(PreviewWebviewRegistry::default())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            preview_webview_create,
            preview_webview_layout,
            preview_webview_navigate,
            preview_webview_reload,
            preview_webview_close_all,
            preview_webview_close,
        ])
        .setup(|app| {
            if cfg!(debug_assertions) {
                app.handle().plugin(
                    tauri_plugin_log::Builder::default()
                        .level(log::LevelFilter::Info)
                        .build(),
                )?;
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
