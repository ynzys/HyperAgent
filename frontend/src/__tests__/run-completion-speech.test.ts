import { afterEach, describe, expect, it, vi } from "vitest";
import { runCompletionSpeechText, speakRunCompletion } from "../run-completion-speech";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Run completion speech", () => {
  it("uses the requested English completion and failure phrases", () => {
    expect(runCompletionSpeechText("succeeded", "en-US")).toBe("HyperAgent task finished");
    expect(runCompletionSpeechText("failed", "en-US")).toBe("HyperAgent task failed");
  });

  it("uses the requested Chinese completion and failure phrases", () => {
    expect(runCompletionSpeechText("succeeded", "zh-CN")).toBe("HyperAgent 任务已经完成");
    expect(runCompletionSpeechText("failed", "zh-CN")).toBe("HyperAgent 任务已经失败");
  });

  it("announces interrupted runs as failures", () => {
    expect(runCompletionSpeechText("interrupted", "en-US")).toBe("HyperAgent task failed");
    expect(runCompletionSpeechText("interrupted", "zh-CN")).toBe("HyperAgent 任务已经失败");
  });

  it("substitutes the localized result into customized reminder text", () => {
    const texts = { zh: "任务{status}了", en: "Your task {status}" };
    expect(runCompletionSpeechText("succeeded", "zh-CN", texts)).toBe("任务完成了");
    expect(runCompletionSpeechText("failed", "en-US", texts)).toBe("Your task failed");
  });

  it("speaks the localized phrase using the matching system voice language", () => {
    class MockSpeechSynthesisUtterance {
      lang = "";
      constructor(readonly text: string) {}
    }
    const speak = vi.fn();
    vi.stubGlobal("SpeechSynthesisUtterance", MockSpeechSynthesisUtterance);
    vi.stubGlobal("speechSynthesis", { speak });

    speakRunCompletion("succeeded", "zh-CN");

    expect(speak).toHaveBeenCalledOnce();
    expect(speak.mock.calls[0][0]).toMatchObject({
      text: "HyperAgent 任务已经完成",
      lang: "zh-CN",
    });
  });
});
