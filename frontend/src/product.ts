import productConfig from "../../product.config.json";

export const PRODUCT = productConfig;
export const PRODUCT_NAME = productConfig.productName;
export const PRODUCT_DISPLAY_NAME = productConfig.displayName || productConfig.productName;
export const PRODUCT_NAME_UPPER = productConfig.productName.toUpperCase();
export const PRODUCT_SLUG = productConfig.slug;
export const TECHNICAL_PREFIX = productConfig.technicalPrefix;
export const RUNTIME_WRITE_TOKEN_HEADER = productConfig.runtime.writeTokenHeader;
export type RuntimeMode = "desktop" | "web";
const configuredRuntimeMode = (import.meta.env[viteEnvName("MODE")] as string | undefined)?.trim().toLowerCase();
export const RUNTIME_MODE: RuntimeMode = configuredRuntimeMode === "web" ? "web" : "desktop";
export const IS_WEB_MODE = RUNTIME_MODE === "web";
export const IS_DESKTOP_MODE = RUNTIME_MODE === "desktop";
export const IS_DEVELOPMENT_BUILD = import.meta.env.MODE === "development";
export const UPDATES_ENABLED = IS_DESKTOP_MODE && !IS_DEVELOPMENT_BUILD;
export const ATTACHMENT_MARKER_PREFIX = productConfig.runtime.attachmentMarkerPrefix;
export const LEGACY_ATTACHMENT_MARKER_PREFIX = productConfig.migration.legacyAttachmentMarkerPrefix;
export const THEME_STORAGE_KEY = productConfig.storage.theme;
export const ACCENT_STORAGE_KEY = productConfig.storage.accent;
export const CHAT_DENSITY_STORAGE_KEY = productConfig.storage.chatDensity;
export const IMAGE_PREVIEW_MODE_STORAGE_KEY = `${PRODUCT_SLUG}.imagePreviewMode.v1`;
export const WEB_CAPABILITY_DEFAULTS_STORAGE_KEY = productConfig.storage.webCapabilityDefaults;
export const LAYOUT_STORAGE_KEY = productConfig.storage.layout;
export const LOCALE_STORAGE_KEY = productConfig.storage.locale;
export const UPDATE_URL_STORAGE_KEY = productConfig.storage.updateUrl;
export const UPDATE_INSTALLING_KEY = productConfig.storage.updateInstalling;
export const UPDATE_PROGRESS_KEY = productConfig.storage.updateProgress;
export const DEFAULT_UPDATE_URL = productConfig.update.defaultUrl;
export const LEGACY_THEME_STORAGE_KEY = productConfig.migration.legacyTheme;
export const LEGACY_ACCENT_STORAGE_KEY = productConfig.migration.legacyAccent;
export const LEGACY_LAYOUT_STORAGE_KEY = productConfig.migration.legacyLayout;
export const LEGACY_LOCALE_STORAGE_KEY = productConfig.migration.legacyLocale;
export const LEGACY_UPDATE_URL_STORAGE_KEY = productConfig.migration.legacyUpdateUrl;
export const LEGACY_UPDATE_INSTALLING_KEY = productConfig.migration.legacyUpdateInstalling;
export const LEGACY_UPDATE_PROGRESS_KEY = productConfig.migration.legacyUpdateProgress;

export function viteEnvName(suffix: string): string {
  return `VITE_${TECHNICAL_PREFIX}_${suffix}`;
}

export function readStorageItem(storage: Pick<Storage, "getItem"> | null | undefined, key: string, legacyKey?: string): string | null {
  const current = storage?.getItem(key) ?? null;
  if (current !== null) return current;
  if (!legacyKey || legacyKey === key) return null;
  return storage?.getItem(legacyKey) ?? null;
}
