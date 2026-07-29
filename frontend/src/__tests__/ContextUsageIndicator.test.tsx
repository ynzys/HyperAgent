import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ContextUsageIndicator } from "../ContextUsageIndicator";
import { api } from "../api";

describe("ContextUsageIndicator", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("shows an estimated usage ratio and its breakdown after the debounce", async () => {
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

    render(<ContextUsageIndicator conversationId="conversation-1" draft="Draft message" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Est. 24k / 32k context | 75%" });
    expect(trigger).toHaveClass("context-usage-trigger");
    expect(trigger.closest(".context-usage")).not.toHaveClass("threshold-reached");

    fireEvent.click(trigger);
    expect(screen.getByRole("region", { name: "Estimated context usage" })).toHaveTextContent("History");
    expect(screen.queryByText(/threshold reached/i)).not.toBeInTheDocument();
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

    render(<ContextUsageIndicator conversationId="conversation-1" draft="" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    const trigger = screen.getByRole("button", { name: "Est. 24k / 32k context | 75%" });
    expect(trigger.closest(".context-usage")).toHaveClass("threshold-reached");
    fireEvent.click(trigger);
    expect(screen.getByText("Automatic compaction threshold reached (75%).")).toBeInTheDocument();
    expect(screen.getByText("Effective history")).toBeInTheDocument();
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

    render(<ContextUsageIndicator conversationId="conversation-1" draft="" conversationRevision="message-1" modelSelectionKey="profile-1:model-1" />);
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });

    expect(screen.getByRole("button", { name: "Est. 8k | Context limit unknown" })).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });
});
