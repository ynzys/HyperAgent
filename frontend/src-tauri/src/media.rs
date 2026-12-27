use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    fs::File,
    io::{self, Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
};
use tauri::{
    http::{header, Method, Request, Response, StatusCode},
    webview::PageLoadEvent,
    Manager, Webview,
};
use uuid::Uuid;

const BLOB_LIMIT: u64 = 4 * 1024 * 1024;
const RANGE_LIMIT: u64 = 1024 * 1024;
// Tauri protocol responses own a complete Vec. Use the streaming HTTP fallback
// if a client requests a larger file without byte ranges.
const FULL_RESPONSE_LIMIT: u64 = 32 * 1024 * 1024;

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub enum MediaSource {
    Project { root: PathBuf, path: PathBuf },
    Local { path: PathBuf },
    Attachment { id: String, name: PathBuf },
}

fn within(root: &Path, path: &Path) -> Result<PathBuf, String> {
    if !root.is_absolute() || path.is_absolute() {
        return Err("Invalid media path".into());
    }
    let root = root.canonicalize().map_err(|e| e.to_string())?;
    let target = root.join(path).canonicalize().map_err(|e| e.to_string())?;
    if !target.starts_with(&root) {
        return Err("Media outside its directory".into());
    }
    Ok(target)
}

impl MediaSource {
    fn resolve(self) -> Result<PathBuf, String> {
        match self {
            Self::Project { root, path } => within(&root, &path),
            Self::Local { path } if path.is_absolute() => {
                path.canonicalize().map_err(|e| e.to_string())
            }
            Self::Local { .. } => Err("Expected absolute media path".into()),
            Self::Attachment { id, name } => {
                let id = Uuid::parse_str(&id).map_err(|e| e.to_string())?;
                let ext = name
                    .extension()
                    .and_then(|s| s.to_str())
                    .ok_or("Missing extension")?;
                let root = super::runtime_data_root()?.join("runtime/message-attachments");
                within(
                    &root,
                    Path::new(&format!("{id}.{}", ext.to_ascii_lowercase())),
                )
            }
        }
    }
}

struct Media {
    file: Mutex<File>,
    size: u64,
    mime: &'static str,
}

impl Media {
    fn open(path: &Path) -> Result<Self, String> {
        let ext = path
            .extension()
            .and_then(|s| s.to_str())
            .unwrap_or_default();
        let mime = match ext.to_ascii_lowercase().as_str() {
            "mp3" => "audio/mpeg",
            "wav" => "audio/wav",
            "ogg" | "oga" | "opus" => "audio/ogg",
            "weba" => "audio/webm",
            "m4a" => "audio/mp4",
            "flac" => "audio/flac",
            "aac" => "audio/aac",
            "mp4" => "video/mp4",
            "mpeg" | "mpg" => "video/mpeg",
            "webm" => "video/webm",
            "mov" => "video/quicktime",
            "mkv" => "video/x-matroska",
            "avi" => "video/x-msvideo",
            _ => return Err("Unsupported media type".into()),
        };
        if !path.is_file() {
            return Err("Expected a media file".into());
        }
        let file = File::open(path).map_err(|e| e.to_string())?;
        let size = file.metadata().map_err(|e| e.to_string())?.len();
        if size == 0 {
            return Err("Empty media file".into());
        }
        Ok(Self {
            file: Mutex::new(file),
            size,
            mime,
        })
    }

    fn read(&self, offset: u64, length: u64) -> io::Result<Vec<u8>> {
        let mut file = self
            .file
            .lock()
            .map_err(|_| io::Error::other("Media unavailable"))?;
        file.seek(SeekFrom::Start(offset))?;
        let mut bytes = vec![0; length as usize];
        file.read_exact(&mut bytes)?;
        Ok(bytes)
    }
}

// The protocol only accepts opaque handles issued to the main webview, never file paths.
#[derive(Default)]
struct MediaFiles {
    page: u64,
    handles: HashMap<String, Arc<Media>>,
}

#[derive(Serialize)]
pub struct MediaHandle {
    token: String,
    mime: &'static str,
    small: bool,
}

#[tauri::command]
pub async fn open_media(webview: Webview, source: MediaSource) -> Result<MediaHandle, String> {
    if webview.label() != "main" {
        return Err("Media preview is restricted to the main window".into());
    }
    let files = webview.state::<Mutex<MediaFiles>>();
    let page = files.lock().map_err(|_| "Media unavailable")?.page;
    let media = tauri::async_runtime::spawn_blocking(move || Media::open(&source.resolve()?))
        .await
        .map_err(|e| e.to_string())??;
    let handle = MediaHandle {
        token: Uuid::new_v4().to_string(),
        mime: media.mime,
        small: media.size <= BLOB_LIMIT,
    };
    let mut files = files.lock().map_err(|_| "Media unavailable")?;
    if files.page != page {
        return Err("Media page closed".into());
    }
    files.handles.insert(handle.token.clone(), Arc::new(media));
    Ok(handle)
}

fn take_media(webview: &Webview, token: &str) -> Result<Arc<Media>, String> {
    if webview.label() != "main" {
        return Err("Invalid media window".into());
    }
    webview
        .state::<Mutex<MediaFiles>>()
        .lock()
        .map_err(|_| "Media unavailable")?
        .handles
        .remove(token)
        .ok_or_else(|| "Expired media handle".into())
}

#[tauri::command]
pub async fn read_small_media(
    webview: Webview,
    token: String,
) -> Result<tauri::ipc::Response, String> {
    let media = take_media(&webview, &token)?;
    if media.size > BLOB_LIMIT {
        return Err("Media requires range requests".into());
    }
    tauri::async_runtime::spawn_blocking(move || media.read(0, media.size))
        .await
        .map_err(|e| e.to_string())?
        .map(tauri::ipc::Response::new)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn close_media(webview: Webview, token: String) {
    let _ = take_media(&webview, &token);
}

// Media elements request one range at a time, often bytes=0- followed by a tail probe.
fn byte_range(value: &str, size: u64) -> Option<(u64, u64)> {
    let final_byte = size.checked_sub(1)?;
    let (first, last) = value.strip_prefix("bytes=")?.split_once('-')?;
    let (start, end) = if first.is_empty() {
        (size.saturating_sub(last.parse().ok()?), final_byte)
    } else {
        let end = if last.is_empty() {
            final_byte
        } else {
            last.parse::<u64>().ok()?.min(final_byte)
        };
        (first.parse::<u64>().ok()?, end)
    };
    if start > end {
        return None;
    }
    Some((start, (end - start + 1).min(RANGE_LIMIT)))
}

fn status(code: StatusCode) -> Response<Vec<u8>> {
    Response::builder().status(code).body(Vec::new()).unwrap()
}

fn serve(media: &Media, request: &Request<Vec<u8>>) -> Response<Vec<u8>> {
    let size = media.size;
    let mut response = Response::builder()
        .header(header::CONTENT_TYPE, media.mime)
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::CACHE_CONTROL, "no-store");
    if request.method() == Method::HEAD {
        return response
            .header(header::CONTENT_LENGTH, size)
            .body(Vec::new())
            .unwrap();
    }
    if request.method() != Method::GET {
        return status(StatusCode::METHOD_NOT_ALLOWED);
    }
    let (start, length) = if let Some(range) = request.headers().get(header::RANGE) {
        let Some((start, length)) = byte_range(range.to_str().unwrap_or_default(), size) else {
            return response
                .status(StatusCode::RANGE_NOT_SATISFIABLE)
                .header(header::CONTENT_RANGE, format!("bytes */{size}"))
                .body(Vec::new())
                .unwrap();
        };
        response = response.status(StatusCode::PARTIAL_CONTENT).header(
            header::CONTENT_RANGE,
            format!("bytes {start}-{}/{size}", start + length - 1),
        );
        (start, length)
    } else if size <= FULL_RESPONSE_LIMIT {
        (0, size)
    } else {
        return status(StatusCode::SERVICE_UNAVAILABLE);
    };
    match media.read(start, length) {
        Ok(bytes) => response
            .header(header::CONTENT_LENGTH, length)
            .body(bytes)
            .unwrap(),
        Err(_) => status(StatusCode::INTERNAL_SERVER_ERROR),
    }
}

pub fn register(builder: tauri::Builder<tauri::Wry>) -> tauri::Builder<tauri::Wry> {
    builder
        .manage(Mutex::new(MediaFiles::default()))
        .on_page_load(|webview, payload| {
            if webview.label() == "main" && matches!(payload.event(), PageLoadEvent::Started) {
                if let Ok(mut files) = webview.state::<Mutex<MediaFiles>>().lock() {
                    files.page += 1;
                    files.handles.clear();
                }
            }
        })
        .register_asynchronous_uri_scheme_protocol("hamedia", |ctx, request, responder| {
            if ctx.webview_label() != "main" {
                responder.respond(status(StatusCode::FORBIDDEN));
                return;
            }
            let token = request.uri().path().trim_start_matches('/');
            let files = ctx.app_handle().state::<Mutex<MediaFiles>>();
            let media = files
                .lock()
                .ok()
                .and_then(|files| files.handles.get(token).cloned());
            let Some(media) = media else {
                responder.respond(status(StatusCode::NOT_FOUND));
                return;
            };
            tauri::async_runtime::spawn_blocking(move || {
                responder.respond(serve(&media, &request))
            });
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn serves_complete_get_or_defers_to_streaming_without_truncation() {
        let dir = std::env::temp_dir().join(Uuid::new_v4().to_string());
        fs::create_dir(&dir).unwrap();
        for (ext, mime) in [
            ("OGA", "audio/ogg"),
            ("opus", "audio/ogg"),
            ("weba", "audio/webm"),
            ("mpeg", "video/mpeg"),
            ("mpg", "video/mpeg"),
        ] {
            let path = dir.join(format!("clip.{ext}"));
            fs::write(&path, b"sample").unwrap();
            assert_eq!(Media::open(&path).unwrap().mime, mime);
        }
        let path = dir.join("large.mp4");
        let file = File::create(&path).unwrap();
        file.set_len(BLOB_LIMIT + 1).unwrap();
        let get = Request::get("/").body(vec![]).unwrap();
        let full = serve(&Media::open(&path).unwrap(), &get);
        assert_eq!(full.status(), StatusCode::OK);
        assert!(!full.headers().contains_key(header::CONTENT_RANGE));
        assert_eq!(full.body().len() as u64, BLOB_LIMIT + 1);
        file.set_len(FULL_RESPONSE_LIMIT + 1).unwrap();
        drop(file);
        let media = Media::open(&path).unwrap();
        assert_eq!(
            serve(&media, &get).status(),
            StatusCode::SERVICE_UNAVAILABLE
        );
        let range = Request::get("/")
            .header(header::RANGE, "bytes=0-")
            .body(vec![])
            .unwrap();
        let part = serve(&media, &range);
        assert_eq!(part.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(part.body().len() as u64, RANGE_LIMIT);
        drop(media);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn parses_bounded_open_and_suffix_ranges() {
        assert_eq!(byte_range("bytes=0-1", 8), Some((0, 2)));
        assert_eq!(byte_range("bytes=3-99", 8), Some((3, 5)));
        assert_eq!(byte_range("bytes=7-", 8), Some((7, 1)));
        assert_eq!(byte_range("bytes=-2", 8), Some((6, 2)));
        assert_eq!(byte_range("bytes=-20", 8), Some((0, 8)));
        assert_eq!(
            byte_range("bytes=1-", BLOB_LIMIT + 1),
            Some((1, RANGE_LIMIT))
        );
        assert_eq!(byte_range("bytes=0-", 0), None);
        for value in [
            "bytes=8-",
            "bytes=3-2",
            "bytes=-0",
            "bytes=-",
            "bytes=0-1,4-5",
            "bad",
        ] {
            assert_eq!(byte_range(value, 8), None, "{value}");
        }
    }

    #[test]
    fn restricts_paths_and_serves_repeatable_ranges() {
        let dir = std::env::temp_dir().join(Uuid::new_v4().to_string());
        let root = dir.join("workspace");
        fs::create_dir_all(&root).unwrap();
        fs::write(dir.join("outside.wav"), b"outside").unwrap();
        fs::write(root.join("clip.MP4"), b"abcdefgh").unwrap();
        fs::write(root.join("empty.mp3"), b"").unwrap();
        fs::write(root.join("notes.txt"), b"text").unwrap();
        assert!(within(&root, Path::new("../outside.wav")).is_err());
        assert!(within(&root, &dir.join("outside.wav")).is_err());
        assert!(Media::open(&root.join("empty.mp3")).is_err());
        assert!(Media::open(&root.join("notes.txt")).is_err());
        let media = Media::open(&within(&root, Path::new("clip.MP4")).unwrap()).unwrap();
        let head = serve(&media, &Request::head("/").body(vec![]).unwrap());
        assert!(head.body().is_empty());
        assert_eq!(head.headers()[header::CONTENT_LENGTH], "8");
        assert_eq!(head.headers()[header::CONTENT_TYPE], "video/mp4");
        let get = |range: &str| {
            serve(
                &media,
                &Request::get("/")
                    .header(header::RANGE, range)
                    .body(vec![])
                    .unwrap(),
            )
        };
        let tail = get("bytes=-3");
        assert_eq!(tail.status(), StatusCode::PARTIAL_CONTENT);
        assert_eq!(tail.headers()[header::CONTENT_RANGE], "bytes 5-7/8");
        assert_eq!(tail.body(), b"fgh");
        assert_eq!(get("bytes=0-1").body(), b"ab");
        let invalid = get("bytes=8-");
        assert_eq!(invalid.status(), StatusCode::RANGE_NOT_SATISFIABLE);
        assert_eq!(invalid.headers()[header::CONTENT_RANGE], "bytes */8");
        drop(media);
        fs::remove_dir_all(dir).unwrap();
    }
}
