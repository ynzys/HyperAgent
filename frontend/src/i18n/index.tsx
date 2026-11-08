import { createContext, type ReactNode, useContext, useMemo, useState } from "react";
import { browserLocales, LOCALE_STORAGE_KEY, MOBILE_LOCALE_STORAGE_KEY, readLocalePreference, readMobileLocalePreference, resolveLocale } from "./locale-resolver";
import { enUS } from "./locales/en-US";
import { zhCN } from "./locales/zh-CN";
import { type Locale, type LocalePreference, type MessageCatalog, type MessageValues } from "./types";
import { PRODUCT_NAME, viteEnvName } from "../product";

const IS_MOBILE_APP = import.meta.env[viteEnvName("MOBILE_APP")] === "true";

export type MessageKey = keyof typeof enUS;

type I18nContextValue = {
  locale: Locale;
  preference: LocalePreference;
  setPreference: (preference: LocalePreference) => void;
  t: (key: MessageKey, values?: MessageValues) => string;
  formatDateTime: (value: Date | string | number, options?: Intl.DateTimeFormatOptions) => string;
  formatNumber: (value: number, options?: Intl.NumberFormatOptions) => string;
};

const catalogs: Record<Locale, MessageCatalog> = {
  "en-US": enUS,
  "zh-CN": zhCN,
};

function formatMessage(template: string, values?: MessageValues): string {
  const merged: MessageValues = { productName: PRODUCT_NAME, productNameUpper: PRODUCT_NAME.toUpperCase(), ...values };
  return template.replace(/\{([A-Za-z0-9_]+)\}/g, (token, name: string) => name in merged ? String(merged[name]) : token);
}

// A stable English fallback keeps isolated component consumers usable in tests
// and embedded surfaces. The application entry point still supplies a provider.
const defaultI18nContext: I18nContextValue = {
  locale: "en-US",
  preference: "system",
  setPreference: () => undefined,
  t(key, values) {
    return formatMessage(enUS[key], values);
  },
  formatDateTime(value, options) {
    return new Intl.DateTimeFormat("en-US", options).format(new Date(value));
  },
  formatNumber(value, options) {
    return new Intl.NumberFormat("en-US", options).format(value);
  },
};

const I18nContext = createContext<I18nContextValue>(defaultI18nContext);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [preference, updatePreference] = useState<LocalePreference>(() => {
    const storage = typeof window === "undefined" ? null : window.localStorage;
    return IS_MOBILE_APP ? readMobileLocalePreference(storage) : readLocalePreference(storage);
  });
  const locale = resolveLocale(preference, browserLocales());
  const value = useMemo<I18nContextValue>(() => ({
    locale,
    preference,
    setPreference(nextPreference) {
      updatePreference(nextPreference);
      if (typeof window !== "undefined") window.localStorage.setItem(IS_MOBILE_APP ? MOBILE_LOCALE_STORAGE_KEY : LOCALE_STORAGE_KEY, nextPreference);
    },
    t(key, values) {
      return formatMessage(catalogs[locale][key] || enUS[key], values);
    },
    formatDateTime(value, options) {
      return new Intl.DateTimeFormat(locale, options).format(new Date(value));
    },
    formatNumber(value, options) {
      return new Intl.NumberFormat(locale, options).format(value);
    },
  }), [locale, preference]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}

export { localeLabels, SUPPORTED_LOCALES, type Locale, type LocalePreference } from "./types";
