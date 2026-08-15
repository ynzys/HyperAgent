export const SUPPORTED_LOCALES = ["en-US", "zh-CN"] as const;

export type Locale = (typeof SUPPORTED_LOCALES)[number];
export type LocalePreference = "system" | Locale;
export type MessageValues = Record<string, string | number>;
export type MessageCatalog = Record<string, string>;

export const localeLabels: Record<Locale, string> = {
  "en-US": "English",
  "zh-CN": "简体中文",
};
