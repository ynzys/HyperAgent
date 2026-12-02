use serde::Deserialize;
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

pub fn home_data_dir(home: &Path) -> PathBuf {
    home.join(&product().paths.data_dir_name)
}
