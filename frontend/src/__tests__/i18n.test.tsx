import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Settings } from "../Settings";
import { I18nProvider, useI18n } from "../i18n";
import { LOCALE_STORAGE_KEY, MOBILE_LOCALE_STORAGE_KEY, readLocalePreference, readMobileLocalePreference, resolveLocale } from "../i18n/locale-resolver";
import { enUS } from "../i18n/locales/en-US";
import { zhCN } from "../i18n/locales/zh-CN";

function LocaleProbe() {
  const { formatDateTime, locale, t } = useI18n();
  return <>
    <output data-testid="locale">{locale}</output>
    <output data-testid="interpolation">{t("settings.cachedModels", { count: 3 })}</output>
    <output data-testid="scope-labels">{t("chat.globalScope")} {t("chat.projectScope")}</output>
    <output data-testid="projects-label">{t("workspace.projects")}</output>
    <output data-testid="date">{formatDateTime("2026-01-02T00:00:00Z", { dateStyle: "short", timeZone: "UTC" })}</output>
  </>;
}

describe("i18n", () => {
  it("defaults mobile to Chinese while preserving the desktop system preference", () => {
    expect(readLocalePreference(localStorage)).toBe("system");
    expect(readMobileLocalePreference(localStorage)).toBe("zh-CN");
    localStorage.setItem(MOBILE_LOCALE_STORAGE_KEY, "en-US");
    expect(readMobileLocalePreference(localStorage)).toBe("en-US");
    expect(readLocalePreference(localStorage)).toBe("system");
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("resolves exact, language-family, and unsupported system locales", () => {
    expect(resolveLocale("system", ["zh-Hant-TW"])).toBe("zh-CN");
    expect(resolveLocale("system", ["en_GB"])).toBe("en-US");
    expect(resolveLocale("system", ["fr-FR"])).toBe("en-US");
    expect(resolveLocale("zh-CN", ["en-US"])).toBe("zh-CN");
  });

  it("only accepts persisted locale preferences that the app supports", () => {
    const storage = new Map<string, string>([[LOCALE_STORAGE_KEY, "zh-CN"]]);
    const storageLike = { getItem: (key: string) => storage.get(key) || null } as Storage;

    expect(readLocalePreference(storageLike)).toBe("zh-CN");
    storage.set(LOCALE_STORAGE_KEY, "fr-FR");
    expect(readLocalePreference(storageLike)).toBe("system");
  });

  it("keeps the initial locale catalogs in lockstep", () => {
    expect(Object.keys(zhCN).sort()).toEqual(Object.keys(enUS).sort());
  });

  it("interpolates messages and formats dates with the active locale", () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    render(<I18nProvider><LocaleProbe /></I18nProvider>);

    expect(screen.getByTestId("locale")).toHaveTextContent("zh-CN");
    expect(screen.getByTestId("interpolation")).not.toHaveTextContent("{count}");
    expect(screen.getByTestId("scope-labels")).toHaveTextContent("全局 项目");
    expect(screen.getByTestId("projects-label")).toHaveTextContent("项目");
    expect(screen.getByTestId("date")).toHaveTextContent(new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeZone: "UTC" }).format(new Date("2026-01-02T00:00:00Z")));
  });

  it("switches the rendered Settings language and persists the choice", () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, "en-US");
    render(<I18nProvider><Settings profiles={[]} theme="dark" resolvedTheme="dark" accent="neutral" webCapabilityDefaults={{ webSearchEnabled: true, webResearchEnabled: false }} chatDensity="standard" onClose={vi.fn()} onThemeChange={vi.fn()} onAccentChange={vi.fn()} onChatDensityChange={vi.fn()} onWebCapabilityDefaultsChange={vi.fn()} onSaved={vi.fn().mockResolvedValue(undefined)} onPermissionSaved={vi.fn()} /></I18nProvider>);

    fireEvent.click(screen.getByRole("button", { name: "Appearance" }));
    expect(screen.getByRole("heading", { name: "Language" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Language preference" }), { target: { value: "zh-CN" } });

    expect(screen.getByRole("heading", { name: "语言" })).toBeInTheDocument();
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("zh-CN");
  });
});
