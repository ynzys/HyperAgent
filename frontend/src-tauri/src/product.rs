use serde::Deserialize;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

#[derive(Debug, Deserialize)]
pub struct ProductPaths {
    #[serde(rename = "dataDirName")]
    pub data_dir_name: String,
    #[serde(rename = "logFileName")]
    pub log_file_name: String,
}

#[derive(Debug, Deserialize)]
pub struct ProductRuntime {
    #[serde(rename = "sidecarName")]
    pub sidecar_name: String,
}

#[derive(Debug, Deserialize)]
pub struct ProductMigration {
    #[serde(rename = "legacyDataDirName")]
    pub legacy_data_dir_name: String,
}

#[derive(Debug, Deserialize)]
pub struct ProductPorts {
    #[serde(rename = "installedRuntime")]
    pub installed_runtime: u16,
}

#[derive(Debug, Deserialize)]
pub struct ProductConfig {
    #[serde(rename = "productName")]
    pub product_name: String,
    #[serde(rename = "technicalPrefix")]
    pub technical_prefix: String,
    pub paths: ProductPaths,
    pub runtime: ProductRuntime,
    pub ports: ProductPorts,
    pub migration: ProductMigration,
}

pub fn product() -> &'static ProductConfig {
    static PRODUCT: OnceLock<ProductConfig> = OnceLock::new();
    PRODUCT.get_or_init(|| {
        serde_json::from_str(include_str!("../../../product.config.json"))
            .expect("product.config.json must be valid JSON")
    })
}

pub fn env_name(suffix: &str) -> String {
    format!("{}_{suffix}", product().technical_prefix)
}

fn has_state(path: &Path) -> bool {
    path.join("foundation.sqlite3").is_file() || path.join(".env").is_file()
}

fn is_stub_state_dir(path: &Path) -> bool {
    if !path.is_dir() {
        return false;
    }
    let entries = match fs::read_dir(path) {
        Ok(entries) => entries,
        Err(_) => return false,
    };
    for entry in entries.flatten() {
        if entry.file_name() != "logs" {
            return false;
        }
    }
    !has_state(path)
}

pub fn home_data_dir(home: &Path) -> PathBuf {
    let current = home.join(&product().paths.data_dir_name);
    let legacy = home.join(&product().migration.legacy_data_dir_name);
    if is_stub_state_dir(&current) && has_state(&legacy) {
        let _ = fs::remove_dir_all(&current);
    }
    if current.exists() {
        return current;
    }
    if legacy.exists() {
        if let Some(parent) = current.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if fs::rename(&legacy, &current).is_ok() {
            return current;
        }
        return legacy;
    }
    current
}
