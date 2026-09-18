import { describe, expect, it } from "vitest";
import { WEB_CAPABILITY_DEFAULTS_STORAGE_KEY } from "../product";
import { DEFAULT_WEB_CAPABILITY_DEFAULTS, readWebCapabilityDefaults, writeWebCapabilityDefaults } from "../web-defaults";

function storageWith(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => { store.set(key, value); },
    raw: store,
  };
}

describe("web capability defaults", () => {
  it("starts a fresh device with web search on and deep research off", () => {
    expect(DEFAULT_WEB_CAPABILITY_DEFAULTS).toEqual({ webSearchEnabled: true, webResearchEnabled: false });
    expect(readWebCapabilityDefaults(storageWith())).toEqual(DEFAULT_WEB_CAPABILITY_DEFAULTS);
    expect(readWebCapabilityDefaults(null)).toEqual(DEFAULT_WEB_CAPABILITY_DEFAULTS);
  });

  it("round-trips a choice", () => {
    const storage = storageWith();
    writeWebCapabilityDefaults(storage, { webSearchEnabled: false, webResearchEnabled: true });
    expect(readWebCapabilityDefaults(storage)).toEqual({ webSearchEnabled: false, webResearchEnabled: true });
    expect(storage.raw.get(WEB_CAPABILITY_DEFAULTS_STORAGE_KEY)).toBe('{"webSearchEnabled":false,"webResearchEnabled":true}');
  });

  it("falls back per field when the stored value is damaged", () => {
    expect(readWebCapabilityDefaults(storageWith({ [WEB_CAPABILITY_DEFAULTS_STORAGE_KEY]: "not json" }))).toEqual(DEFAULT_WEB_CAPABILITY_DEFAULTS);
    expect(readWebCapabilityDefaults(storageWith({ [WEB_CAPABILITY_DEFAULTS_STORAGE_KEY]: "[]" }))).toEqual(DEFAULT_WEB_CAPABILITY_DEFAULTS);
    expect(readWebCapabilityDefaults(storageWith({ [WEB_CAPABILITY_DEFAULTS_STORAGE_KEY]: '{"webSearchEnabled":"yes"}' })))
      .toEqual({ webSearchEnabled: true, webResearchEnabled: false });
    expect(readWebCapabilityDefaults(storageWith({ [WEB_CAPABILITY_DEFAULTS_STORAGE_KEY]: '{"webSearchEnabled":false}' })))
      .toEqual({ webSearchEnabled: false, webResearchEnabled: false });
  });
});
