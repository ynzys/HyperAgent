import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { parseRunEventFrame } from "../run-events";

afterEach(() => vi.unstubAllGlobals());

describe("running status transport", () => {
  it("registers and parses durable run.status SSE frames", () => {
    const listeners = new Map<string, (event: MessageEvent) => void>();
    const close = vi.fn();
    class FakeEventSource {
      close = close;
      addEventListener(kind: string, listener: (event: MessageEvent) => void) { listeners.set(kind, listener); }
    }
    vi.stubGlobal("EventSource", FakeEventSource);
    const handler = vi.fn();
    const stream = api.events("r1", handler);
    const frame = { sequence: 7, payload: { version: "run_event.v1", run_id: "r1", status: "running" } };
    expect(listeners.has("run.status")).toBe(true);
    listeners.get("run.status")!(new MessageEvent("run.status", { data: JSON.stringify(frame) }));
    expect(handler).toHaveBeenCalledWith({ kind: "run.status", ...frame });
    expect(parseRunEventFrame("run.status", frame)).toEqual({ kind: "run.status", ...frame });
    stream.close();
    expect(close).toHaveBeenCalledOnce();
  });

  it("shares one EventSource between Run consumers and replays events to late subscribers", async () => {
    const sources: Array<{
      listeners: Map<string, (event: MessageEvent) => void>;
      close: ReturnType<typeof vi.fn>;
    }> = [];
    class FakeEventSource {
      listeners = new Map<string, (event: MessageEvent) => void>();
      close = vi.fn();
      constructor() { sources.push(this); }
      addEventListener(kind: string, listener: (event: MessageEvent) => void) { this.listeners.set(kind, listener); }
    }
    vi.stubGlobal("EventSource", FakeEventSource);
    const firstHandler = vi.fn();
    const secondHandler = vi.fn();
    const first = api.events("r-shared", firstHandler);
    const source = sources[0];
    const firstFrame = { sequence: 1, payload: { version: "run_event.v1", run_id: "r-shared", status: "running" } };
    source.listeners.get("run.status")!(new MessageEvent("run.status", { data: JSON.stringify(firstFrame) }));

    const second = api.events("r-shared", secondHandler);
    await Promise.resolve();

    expect(sources).toHaveLength(1);
    expect(secondHandler).toHaveBeenCalledWith({ kind: "run.status", ...firstFrame });

    const secondFrame = { sequence: 2, payload: { version: "run_event.v1", run_id: "r-shared", status: "running" } };
    source.listeners.get("run.status")!(new MessageEvent("run.status", { data: JSON.stringify(secondFrame) }));
    expect(firstHandler).toHaveBeenCalledTimes(2);
    expect(secondHandler).toHaveBeenCalledTimes(2);

    first.close();
    expect(source.close).not.toHaveBeenCalled();
    source.listeners.get("run.status")!(new MessageEvent("run.status", { data: JSON.stringify({ ...secondFrame, sequence: 3 }) }));
    expect(firstHandler).toHaveBeenCalledTimes(2);
    expect(secondHandler).toHaveBeenCalledTimes(3);

    second.close();
    expect(source.close).toHaveBeenCalledOnce();
  });

  it("keeps running status in durable event-log responses", async () => {
    const event = { kind: "run.status", sequence: 1, payload: { run_id: "r1", status: "running" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ events: [event] }))));
    expect(await api.runEventLog("r1")).toEqual({ events: [event] });
  });
});
