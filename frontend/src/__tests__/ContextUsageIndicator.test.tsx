import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ContextUsageIndicator } from "../ContextUsageIndicator";
import { api } from "../api";

describe("ContextUsageIndicator", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("shows usage details in the compact icon tooltip and compacts on click", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "contextUsage").mockResolvedValue({
      estimated_prompt_tokens: 24000,
      history_tokens: 21400,
      draft_tokens: 1200,
      system_tokens: 1400,
      context_window: 32000,
      remaining_tokens: 8000,
      usage_ratio: 0.75,
      auto_compact_threshold: 0.8,
      is_estimate: true,
    });

    const onCompact = vi.fn();
    render(<ContextUsageIndicator conversationId="conversation-1" draft="Draft message" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" canCompact compacting={false} onCompact={onCompact} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Compact context" });
    expect(trigger).toHaveClass("context-usage-trigger");
    expect(trigger.querySelector(".context-usage-glyph")).toHaveClass("has-progress");
    expect(trigger.closest(".context-usage")).not.toHaveClass("threshold-reached");
    expect(trigger.closest(".context-usage")).toHaveAttribute("data-tooltip", "Est. 24k / 32k context | 75%\nAuto compact: 80%\nClick to compact context");

    fireEvent.click(trigger);
    expect(onCompact).toHaveBeenCalledOnce();
  });

  it("uses the global compaction threshold as the only warning condition", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "contextUsage").mockResolvedValue({
      estimated_prompt_tokens: 24000,
      history_tokens: 21400,
      draft_tokens: 1200,
      system_tokens: 1400,
      context_window: 32000,
      remaining_tokens: 8000,
      usage_ratio: 0.75,
      auto_compact_threshold: 0.75,
      is_compacted: true,
      is_estimate: true,
    });

    render(<ContextUsageIndicator conversationId="conversation-1" draft="" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" canCompact compacting={false} onCompact={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Compact context" });
    expect(trigger.closest(".context-usage")).toHaveClass("threshold-reached");
    expect(trigger.closest(".context-usage")).toHaveAttribute("data-tooltip", "Est. 24k / 32k context | 75%\nAuto compact: 75%\nClick to compact context");
  });

  it("labels provider-reported usage as used rather than estimated", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "contextUsage").mockResolvedValue({
      estimated_prompt_tokens: 54000,
      history_tokens: 54000,
      draft_tokens: 0,
      system_tokens: 0,
      context_window: 1000000,
      remaining_tokens: 946000,
      usage_ratio: 0.054,
      auto_compact_threshold: 0.85,
      is_estimate: false,
      usage_source: "provider_usage",
    });

    render(<ContextUsageIndicator conversationId="conversation-1" draft="" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" canCompact compacting={false} onCompact={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Compact context" });
    expect(trigger.closest(".context-usage")).toHaveAttribute("data-tooltip", "Used 54k / 1000k context | 5%\nAuto compact: 85%\nClick to compact context");
  });

  it("does not manufacture a percentage when the context limit is unknown", async () => {
    vi.useFakeTimers();
    vi.spyOn(api, "contextUsage").mockResolvedValue({
      estimated_prompt_tokens: 8000,
      history_tokens: 6800,
      draft_tokens: 1200,
      context_window: null,
      auto_compact_threshold: 0.85,
      is_estimate: true,
    });

    render(<ContextUsageIndicator conversationId="conversation-1" draft="" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" canCompact compacting={false} onCompact={vi.fn()} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Compact context" });
    expect(trigger.closest(".context-usage")).toHaveAttribute("data-tooltip", "Est. 8k | Context limit unknown\nAuto compact: 85%\nClick to compact context");
  });
});
