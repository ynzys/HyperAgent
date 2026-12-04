import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api";
import { parseQwenRealtimeEvent, pcm16, startRealtimeSpeech } from "../realtime-speech";
import { withRealtimeSpeechPreview } from "../realtime-speech-preview";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("QwenCloud real-time speech protocol helpers", () => {
  it("encodes mono samples as little-endian 16 kHz PCM", () => {
    const pcm = pcm16(new Float32Array([-1, 0, 1]), 16000);
    const view = new DataView(pcm.buffer);
    expect(pcm.byteLength).toBe(6);
    expect(view.getInt16(0, true)).toBe(-32768);
    expect(view.getInt16(2, true)).toBe(0);
    expect(view.getInt16(4, true)).toBe(32767);
  });

  it("resamples captured audio to 16 kHz", () => {
    expect(pcm16(new Float32Array([0, 0.5, 1]), 48000).byteLength).toBe(2);
  });

  it("shows the growing preview after existing draft text", () => {
    expect(withRealtimeSpeechPreview("已有内容", "当前句子继续"))
      .toBe("已有内容 当前句子继续");
    expect(withRealtimeSpeechPreview("已有内容 ", "当前句子继续"))
      .toBe("已有内容 当前句子继续");
  });

  it("reads QwenCloud transcription events", () => {
    expect(parseQwenRealtimeEvent(JSON.stringify({
      type: "conversation.item.input_audio_transcription.text", text: "你好", stash: "世界",
    }))).toEqual({ type: "conversation.item.input_audio_transcription.text", text: "你好世界", error: undefined });
    expect(parseQwenRealtimeEvent(JSON.stringify({ type: "conversation.item.input_audio_transcription.delta", delta: "你好" })))
      .toEqual({ type: "conversation.item.input_audio_transcription.delta", text: "你好", error: undefined });
    expect(parseQwenRealtimeEvent(JSON.stringify({ type: "conversation.item.input_audio_transcription.completed", transcript: "你好世界" })))
      .toEqual({ type: "conversation.item.input_audio_transcription.completed", text: "你好世界", error: undefined });
    expect(parseQwenRealtimeEvent("invalid json")).toBeNull();
  });

  it("replaces interim text previews and waits for server session completion on stop", async () => {
    const originalMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices");
    const sentEvents: Array<{ type: string; session?: { turn_detection?: unknown } }> = [];
    let socket: FakeWebSocket | null = null;
    const createScriptProcessorSpy = vi.fn((_bufferSize: number, _inputChannels: number, _outputChannels: number) => ({ connect: vi.fn(), disconnect: vi.fn(), onaudioprocess: null }));

    class FakeWebSocket {
      static OPEN = 1;
      readyState = FakeWebSocket.OPEN;
      listeners = new Map<string, Set<(event: MessageEvent | Event) => void>>();

      constructor() {
        socket = this;
      }

      addEventListener(type: string, listener: (event: MessageEvent | Event) => void) {
        const listeners = this.listeners.get(type) ?? new Set();
        listeners.add(listener);
        this.listeners.set(type, listeners);
      }

      removeEventListener(type: string, listener: (event: MessageEvent | Event) => void) {
        this.listeners.get(type)?.delete(listener);
      }

      dispatch(type: string, event: MessageEvent | Event) {
        this.listeners.get(type)?.forEach((listener) => listener(event));
      }

      send(value: string) {
        const event = JSON.parse(value) as { type: string; session?: { turn_detection?: unknown } };
        sentEvents.push(event);
        if (event.type === "session.finish") {
          this.dispatch("message", new MessageEvent("message", {
            data: JSON.stringify({ type: "conversation.item.input_audio_transcription.completed", transcript: "今天天气晴朗" }),
          }));
          this.dispatch("message", new MessageEvent("message", {
            data: JSON.stringify({ type: "session.finished" }),
          }));
        }
      }

      close() {
        this.readyState = 3;
      }
    }

    class FakeAudioContext {
      state = "running";
      destination = {};
      createMediaStreamSource() { return { connect: vi.fn(), disconnect: vi.fn() }; }
      createScriptProcessor(bufferSize: number, inputChannels: number, outputChannels: number) {
        return createScriptProcessorSpy(bufferSize, inputChannels, outputChannels);
      }
      createGain() { return { gain: { value: 1 }, connect: vi.fn(), disconnect: vi.fn() }; }
      async close() { this.state = "closed"; }
    }

    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal("AudioContext", FakeAudioContext);
    vi.spyOn(api, "realtimeSpeechSession").mockResolvedValue({
      provider: "qianwen_cloud", websocket_url: "wss://example.test/realtime",
      vad_silence_duration_ms: 1400, audio_chunk_size_samples: 2048,
    });
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
    });

    try {
      const onInterim = vi.fn();
      const onFinal = vi.fn();
      const start = startRealtimeSpeech("chat-1", {
        onInterim, onFinal, onError: vi.fn(),
      }, new AbortController().signal);
      await vi.waitFor(() => expect(socket).not.toBeNull());
      socket!.dispatch("open", new Event("open"));
      const connection = await start;
      socket!.dispatch("message", new MessageEvent("message", {
        data: JSON.stringify({ type: "conversation.item.input_audio_transcription.text", text: "今天", stash: "天气" }),
      }));
      socket!.dispatch("message", new MessageEvent("message", {
        data: JSON.stringify({ type: "conversation.item.input_audio_transcription.text", text: "今天", stash: "天气晴朗" }),
      }));
      expect(onInterim).toHaveBeenLastCalledWith("今天天气晴朗");
      await connection.stop(false);

      expect(sentEvents[0]).toMatchObject({
        type: "session.update",
        session: { turn_detection: { type: "server_vad", silence_duration_ms: 1400 } },
      });
      expect(createScriptProcessorSpy).toHaveBeenCalledWith(2048, 1, 1);
      expect(sentEvents.some((event) => event.type === "input_audio_buffer.commit")).toBe(false);
      expect(sentEvents.some((event) => event.type === "session.finish")).toBe(true);
      expect(onFinal).toHaveBeenCalledWith("今天天气晴朗");
      expect(onInterim).toHaveBeenLastCalledWith("");
    } finally {
      if (originalMediaDevices) Object.defineProperty(navigator, "mediaDevices", originalMediaDevices);
      else Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("reports a stalled browser microphone permission request", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("AudioContext", class {});
    const createSession = vi.spyOn(api, "realtimeSpeechSession");
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia: vi.fn(() => new Promise(() => {})) },
    });

    const start = startRealtimeSpeech("chat-1", {
      onInterim: vi.fn(), onFinal: vi.fn(), onError: vi.fn(),
    }, new AbortController().signal);
    const assertion = expect(start).rejects.toThrow("等待麦克风权限超时");
    await vi.advanceTimersByTimeAsync(15_000);
    await assertion;
    expect(createSession).not.toHaveBeenCalled();
  });

  it("identifies when the WebView lacks real-time audio processing support", async () => {
    vi.stubGlobal("AudioContext", undefined);
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true, value: { getUserMedia: vi.fn() },
    });

    await expect(startRealtimeSpeech("chat-1", {
      onInterim: vi.fn(), onFinal: vi.fn(), onError: vi.fn(),
    }, new AbortController().signal)).rejects.toThrow("当前环境未提供实时音频处理接口");
  });

  it("keeps the WebSocket close status when the connection is rejected during handshake", async () => {
    vi.stubGlobal("AudioContext", class {});
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true, value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [] }) },
    });
    vi.spyOn(api, "realtimeSpeechSession").mockResolvedValue({
      websocket_url: "wss://api.test/speech?ticket=one-use", vad_silence_duration_ms: 800,
    } as Awaited<ReturnType<typeof api.realtimeSpeechSession>>);
    let socket: MockWebSocket | null = null;
    class MockWebSocket {
      static OPEN = 1;
      readyState = 0;
      listeners = new Map<string, EventListener[]>();
      constructor(public url: string) { socket = this; }
      addEventListener(type: string, listener: EventListener) { this.listeners.set(type, [...(this.listeners.get(type) || []), listener]); }
      removeEventListener(type: string, listener: EventListener) { this.listeners.set(type, (this.listeners.get(type) || []).filter((item) => item !== listener)); }
      dispatch(type: string, event: Event) { for (const listener of this.listeners.get(type) || []) listener(event); }
      close() {}
    }
    vi.stubGlobal("WebSocket", MockWebSocket);
    const started = startRealtimeSpeech("chat-1", { onInterim: vi.fn(), onFinal: vi.fn(), onError: vi.fn() }, new AbortController().signal);
    await vi.waitFor(() => expect(socket).not.toBeNull());
    socket!.dispatch("error", new Event("error"));
    socket!.dispatch("close", Object.assign(new Event("close"), { code: 4401, reason: "session unavailable" }));
    await expect(started).rejects.toThrow("实时语音连接失败（4401：session unavailable）");
  });
});
