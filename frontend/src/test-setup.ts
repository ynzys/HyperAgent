import "@testing-library/jest-dom";

// Fail any test that triggers an unmocked network request. Tests should spy
// on api.* functions instead of letting fetch reach 127.0.0.1:8865.
globalThis.fetch = (() => {
  throw new Error("Unmocked fetch — spy on api.* instead");
}) as typeof globalThis.fetch;

class GuardedEventSource {
  constructor(url: string | URL) {
    throw new Error(`Unmocked EventSource(${url}) — spy on api.events instead`);
  }
}
(globalThis as unknown as { EventSource: typeof GuardedEventSource }).EventSource = GuardedEventSource;
