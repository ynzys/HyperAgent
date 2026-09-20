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

  it("keeps running status in durable event-log responses", async () => {
    const event = { kind: "run.status", sequence: 1, payload: { run_id: "r1", status: "running" } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ events: [event] }))));
    expect(await api.runEventLog("r1")).toEqual({ events: [event] });
  });
});
