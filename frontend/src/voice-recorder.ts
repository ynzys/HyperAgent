import { Capacitor, registerPlugin } from "@capacitor/core";

interface AndroidVoiceRecorder {
  start(): Promise<void>;
  stop(options: { cancel: boolean }): Promise<{ base64?: string; mimeType?: string }>;
}
const nativeRecorder = registerPlugin<AndroidVoiceRecorder>("VoiceRecorder");
export type VoiceRecording = { stop: (cancel: boolean) => Promise<File | null> };

export async function startVoiceRecording(): Promise<VoiceRecording> {
  if (Capacitor.isNativePlatform() && Capacitor.getPlatform() === "android") {
    await nativeRecorder.start();
    return {
      async stop(cancel) {
        const result = await nativeRecorder.stop({ cancel });
        if (cancel || !result.base64) return null;
        const bytes = Uint8Array.from(atob(result.base64), (character) => character.charCodeAt(0));
        return new File([bytes], `voice-${Date.now()}.m4a`, { type: result.mimeType || "audio/mp4" });
      },
    };
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") throw new Error("unsupported");
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  try {
    const mimeType = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/aac"].find((type) => MediaRecorder.isTypeSupported?.(type));
    const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    const chunks: Blob[] = [];
    let failed = false;
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    const finished = new Promise<void>((resolve) => {
      recorder.onstop = () => { stream.getTracks().forEach((track) => track.stop()); resolve(); };
      recorder.onerror = () => { failed = true; stream.getTracks().forEach((track) => track.stop()); resolve(); };
    });
    recorder.start();
    return {
      async stop(cancel) {
        if (recorder.state !== "inactive") recorder.stop();
        await finished;
        if (cancel) return null;
        if (failed) throw new Error("recording_failed");
        if (!chunks.length) return null;
        const type = recorder.mimeType || "audio/webm";
        const extension = type.includes("mp4") ? "m4a" : type.includes("aac") ? "aac" : "weba";
        return new File(chunks, `voice-${Date.now()}.${extension}`, { type });
      },
    };
  } catch (error) {
    stream.getTracks().forEach((track) => track.stop());
    throw error;
  }
}
