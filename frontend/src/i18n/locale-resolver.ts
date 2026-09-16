import { type Locale, type LocalePreference, SUPPORTED_LOCALES } from "./types";

import { LEGACY_LOCALE_STORAGE_KEY, LOCALE_STORAGE_KEY, readStorageItem } from "../product";

export { LOCALE_STORAGE_KEY } from "../product";
export const DEFAULT_LOCALE: Locale = "en-US";

function supportedLocale(value: string): Locale | null {
  return (SUPPORTED_LOCALES as readonly string[]).includes(value) ? value as Locale : null;
}

function resolveRequestedLocale(value: string | undefined): Locale | null {
  if (!value) return null;
  const normalized = value.replace(/_/g, "-");
  const exact = supportedLocale(normalized);
  if (exact) return exact;
  const language = normalized.split("-")[0]?.toLowerCase();
  if (language === "zh") return "zh-CN";
  if (language === "en") return "en-US";
  return null;
}

export function resolveLocale(preference: LocalePreference, systemLocales: readonly string[] = []): Locale {
  if (preference !== "system") return preference;
  for (const value of systemLocales) {
    const resolved = resolveRequestedLocale(value);
    if (resolved) return resolved;
  }
  return DEFAULT_LOCALE;
}

export function readLocalePreference(storage: Storage | null): LocalePreference {
  const stored = readStorageItem(storage, LOCALE_STORAGE_KEY, LEGACY_LOCALE_STORAGE_KEY);
  return stored === "system" || Boolean(supportedLocale(stored || "")) ? stored as LocalePreference : "system";
}

export function browserLocales(): readonly string[] {
  if (typeof navigator === "undefined") return [];
  return navigator.languages?.length ? navigator.languages : [navigator.language];
}
