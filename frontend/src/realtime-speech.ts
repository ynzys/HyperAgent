import { api } from "./api";

export type RealtimeSpeechCallbacks = {
  onInterim: (text: string) => void;
  onFinal: (text: string) => void;
  onError: (message: string) => void;
  onConnecting?: () => void;
};

export type RealtimeSpeechConnection = {
  stop: (cancel: boolean) => Promise<void>;
};

export type RealtimeSpeechConnectionPhase = "idle" | "requesting-microphone" | "starting" | "recording" | "stopping";

const STARTUP_TIMEOUT_MS = 15_000;
const DEFAULT_AUDIO_CHUNK_SIZE_SAMPLES = 4096;
const VAD_SILENCE_DURATION_MS = 800;
const SESSION_FINISH_TIMEOUT_PADDING_MS = 2_000;

function requestMicrophoneStream(signal: AbortSignal): Promise<MediaStream> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      window.clearTimeout(timeout);
      signal.removeEventListener("abort", abort);
    };
    const abort = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new DOMException("Voice start cancelled", "AbortError"));
    };
    const timeout = window.setTimeout(() => {
      settled = true;
      signal.removeEventListener("abort", abort);
      reject(new Error("等待麦克风权限超时，请允许当前网站使用麦克风后重试"));
    }, STARTUP_TIMEOUT_MS);
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) {
      abort();
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
      .then((stream) => {
        if (settled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        settled = true;
        cleanup();
        resolve(stream);
      })
      .catch((error: unknown) => {
        if (settled) return;
        settled = true;
        cleanup();
        reject(error);
      });
  });
}

function withStartupTimeout<T>(promise: Promise<T>, message: string): Promise<T> {
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => reject(new Error(message)), STARTUP_TIMEOUT_MS);
    promise.then(
      (value) => { window.clearTimeout(timeout); resolve(value); },
      (error: unknown) => { window.clearTimeout(timeout); reject(error); },
    );
  });
}

export function pcm16(samples: Float32Array, sampleRate: number): Uint8Array {
  const outputCount = Math.max(1, Math.floor(samples.length * 16000 / sampleRate));
  const pcm = new Uint8Array(outputCount * 2);
  const view = new DataView(pcm.buffer);
  for (let index = 0; index < outputCount; index += 1) {
    const sourceIndex = index * sampleRate / 16000;
    const leftIndex = Math.min(Math.floor(sourceIndex), samples.length - 1);
    const rightIndex = Math.min(leftIndex + 1, samples.length - 1);
    const fraction = sourceIndex - leftIndex;
    const sample = Math.max(-1, Math.min(1, samples[leftIndex] * (1 - fraction) + samples[rightIndex] * fraction));
    view.setInt16(index * 2, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
  }
  return pcm;
}

export function parseQwenRealtimeEvent(data: string): { type?: string; text?: string; error?: string } | null {
  try {
    const event = JSON.parse(data) as {
      type?: string;
      delta?: unknown;
      text?: unknown;
      stash?: unknown;
      transcript?: unknown;
      error?: { message?: unknown };
    };
    return {
      type: event.type,
      text: typeof event.text === "string"
        ? event.text + (typeof event.stash === "string" ? event.stash : "")
        : typeof event.delta === "string" ? event.delta
          : typeof event.transcript === "string" ? event.transcript : undefined,
      error: typeof event.error?.message === "string" ? event.error.message : undefined,
    };
  } catch {
    return null;
  }
}

export async function startRealtimeSpeech(
  conversationId: string,
  callbacks: RealtimeSpeechCallbacks,
  signal: AbortSignal,
  createSession?: () => ReturnType<typeof api.realtimeSpeechSession>,
): Promise<RealtimeSpeechConnection> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("当前环境未提供麦克风采集接口，无法录音");
  }
  if (typeof AudioContext === "undefined") {
    throw new Error("当前环境未提供实时音频处理接口，无法实时语音识别");
  }
  const stream = await requestMicrophoneStream(signal);
  let audioContext: AudioContext | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let processor: ScriptProcessorNode | null = null;
  let mute: GainNode | null = null;
  let socket: WebSocket | null = null;
  let stopped = false;
  let finishResolve: (() => void) | null = null;
  let interimText = "";
  let serverError: string | null = null;
  const releaseAudio = async () => {
    processor?.disconnect();
    source?.disconnect();
    mute?.disconnect();
    stream.getTracks().forEach((track) => track.stop());
    if (audioContext && audioContext.state !== "closed") await audioContext.close();
  };
  try {
    if (signal.aborted) throw new DOMException("Voice start cancelled", "AbortError");
    callbacks.onConnecting?.();
    const session = await withStartupTimeout(
      createSession ? createSession() : api.realtimeSpeechSession(conversationId),
      "获取实时语音会话超时，请检查 Web 服务连接后重试",
    );
    const vadSilenceDurationMs = session.vad_silence_duration_ms ?? VAD_SILENCE_DURATION_MS;
    if (signal.aborted) throw new DOMException("Voice start cancelled", "AbortError");
    socket = new WebSocket(session.websocket_url);
    await new Promise<void>((resolve, reject) => {
      const opened = () => { cleanup(); resolve(); };
      // Browsers emit error before close; keep listening so we retain the close code.
      const failed = () => {};
      const closed = (event: CloseEvent) => { cleanup(); reject(new Error(`实时语音连接失败（${event.code}${event.reason ? `：${event.reason}` : ""}），请检查登录授权及服务器连接`)); };
      const abort = () => { cleanup(); socket?.close(); reject(new DOMException("Voice start cancelled", "AbortError")); };
      const timeout = window.setTimeout(() => { cleanup(); socket?.close(); reject(new Error("WebSocket 连接超时，请检查 Web 反向代理是否支持 Upgrade")); }, STARTUP_TIMEOUT_MS);
      const cleanup = () => { window.clearTimeout(timeout); socket?.removeEventListener("open", opened); socket?.removeEventListener("error", failed); socket?.removeEventListener("close", closed); signal.removeEventListener("abort", abort); };
      socket!.addEventListener("open", opened, { once: true });
      socket!.addEventListener("error", failed, { once: true });
      socket!.addEventListener("close", closed, { once: true });
      if (signal.aborted) abort();
      else signal.addEventListener("abort", abort, { once: true });
    });
    if (signal.aborted) throw new DOMException("Voice start cancelled", "AbortError");
    socket.send(JSON.stringify({
      event_id: crypto.randomUUID(), type: "session.update",
      session: { modalities: ["text"], input_audio_format: "pcm", sample_rate: 16000,
        input_audio_transcription: { language: "zh" },
        turn_detection: {
          type: "server_vad", threshold: 0.2,
          silence_duration_ms: vadSilenceDurationMs,
        } },
    }));
    socket.addEventListener("message", (event: MessageEvent<string>) => {
      if (typeof event.data !== "string") return;
      const message = parseQwenRealtimeEvent(event.data);
      if (!message) return;
      if (message.type?.endsWith("input_audio_transcription.text") && message.text !== undefined) {
        interimText = message.text;
        callbacks.onInterim(interimText);
      } else if (message.type?.endsWith("input_audio_transcription.delta") && message.text) {
        interimText += message.text;
        callbacks.onInterim(interimText);
      } else if (message.type?.endsWith("input_audio_transcription.completed")) {
        if (message.text) callbacks.onFinal(message.text);
        interimText = "";
        callbacks.onInterim("");
      } else if (message.type === "error") {
        serverError = message.error || "千问云实时语音识别失败";
        callbacks.onError(serverError);
      }
      if (message.type === "session.finished") finishResolve?.();
    });
    socket.addEventListener("close", (event: CloseEvent) => {
      if (!stopped) callbacks.onError(serverError || `实时语音连接已中断（${event.code}${event.reason ? `：${event.reason}` : ""}）`);
      finishResolve?.();
    });
    socket.addEventListener("error", () => { if (!stopped) callbacks.onError("实时语音连接发生错误"); });
    audioContext = new AudioContext();
    source = audioContext.createMediaStreamSource(stream);
    processor = audioContext.createScriptProcessor(session.audio_chunk_size_samples ?? DEFAULT_AUDIO_CHUNK_SIZE_SAMPLES, 1, 1);
    mute = audioContext.createGain();
    mute.gain.value = 0;
    processor.onaudioprocess = (event) => {
      if (stopped || socket?.readyState !== WebSocket.OPEN) return;
      const audio = btoa(String.fromCharCode(...pcm16(event.inputBuffer.getChannelData(0), event.inputBuffer.sampleRate)));
      socket.send(JSON.stringify({ event_id: crypto.randomUUID(), type: "input_audio_buffer.append", audio }));
    };
    source.connect(processor);
    processor.connect(mute);
    mute.connect(audioContext.destination);
    return {
      async stop(cancel) {
        if (stopped) return;
        stopped = true;
        await releaseAudio();
        if (socket?.readyState !== WebSocket.OPEN) { socket?.close(); return; }
        if (cancel) { socket.close(1000, "cancelled"); return; }
        const completed = new Promise<void>((resolve) => { finishResolve = resolve; });
        if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ event_id: crypto.randomUUID(), type: "session.finish" }));
        const finishTimeoutMs = Math.max(2_000, vadSilenceDurationMs + SESSION_FINISH_TIMEOUT_PADDING_MS);
        await Promise.race([completed, new Promise<void>((resolve) => setTimeout(resolve, finishTimeoutMs))]);
        finishResolve = null;
        if (socket.readyState === WebSocket.OPEN) socket.close(1000, "finished");
      },
    };
  } catch (error) {
    socket?.close();
    await releaseAudio();
    throw error;
  }
}
