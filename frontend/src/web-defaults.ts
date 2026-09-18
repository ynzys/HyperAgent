import { readStorageItem, WEB_CAPABILITY_DEFAULTS_STORAGE_KEY } from "./product";

/**
 * Which network capabilities the composer starts a session with.
 *
 * This is an input-area default, not runtime configuration: the backend only ever sees
 * the capabilities attached to a message, so the choice lives with the other device
 * preferences rather than in application settings.
 */
export type WebCapabilityDefaults = {
  webSearchEnabled: boolean;
  webResearchEnabled: boolean;
};

export const DEFAULT_WEB_CAPABILITY_DEFAULTS: WebCapabilityDefaults = {
  webSearchEnabled: true,
  webResearchEnabled: false,
};

export function readWebCapabilityDefaults(storage: Pick<Storage, "getItem"> | null | undefined): WebCapabilityDefaults {
  try {
    const saved = readStorageItem(storage, WEB_CAPABILITY_DEFAULTS_STORAGE_KEY);
    if (!saved) return DEFAULT_WEB_CAPABILITY_DEFAULTS;
    const parsed: unknown = JSON.parse(saved);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return DEFAULT_WEB_CAPABILITY_DEFAULTS;
    const record = parsed as Record<string, unknown>;
    return {
      webSearchEnabled: typeof record.webSearchEnabled === "boolean" ? record.webSearchEnabled : DEFAULT_WEB_CAPABILITY_DEFAULTS.webSearchEnabled,
      webResearchEnabled: typeof record.webResearchEnabled === "boolean" ? record.webResearchEnabled : DEFAULT_WEB_CAPABILITY_DEFAULTS.webResearchEnabled,
    };
  } catch {
    return DEFAULT_WEB_CAPABILITY_DEFAULTS;
  }
}

export function writeWebCapabilityDefaults(storage: Pick<Storage, "setItem"> | null | undefined, value: WebCapabilityDefaults): void {
  try {
    storage?.setItem(WEB_CAPABILITY_DEFAULTS_STORAGE_KEY, JSON.stringify(value));
  } catch {
    // localStorage is unavailable in some test or private contexts.
  }
}
