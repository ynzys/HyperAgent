import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { api, type Conversation, type Detail, type Project } from "../api";

const project: Project = {
  id: "project-1",
  canonical_path: "C:/workspace/demo",
  display_name: "Demo",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

const conversation: Conversation = {
  id: "conversation-1",
  project_id: project.id,
  title: "Existing chat",
  lifecycle_state: "active",
  updated_at: "2026-07-29T00:00:00Z",
};

const detailWithActiveRun: Detail = {
  conversation,
  messages: [{ id: "message-1", role: "user", run_id: "run-1", content: "Continue", state: "complete", created_at: "2026-07-29T00:00:00Z" }],
  runs: [{ id: "run-1", trigger_message_id: "message-1", status: "running", sequence: 1, capability_summary: null, side_effect_event_count: 0 }],
  approvals: [],
  artifacts: [],
};

describe("App run resubscription", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("subscribes to the active run when its chat is selected from the list", async () => {
    const eventsSpy = vi.spyOn(api, "events").mockImplementation((_runId, _handler) => ({ close: vi.fn() }));
    vi.spyOn(api, "projects").mockResolvedValue([project]);
    vi.spyOn(api, "profiles").mockResolvedValue([]);
    vi.spyOn(api, "conversations").mockResolvedValue([conversation]);
    vi.spyOn(api, "conversation").mockResolvedValue(detailWithActiveRun);
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    render(<App />);
    const expander = await screen.findByLabelText(/(Expand|Collapse) chats for Demo/);
    if (expander.getAttribute("aria-label")?.startsWith("Expand")) fireEvent.click(expander);
    fireEvent.click((await screen.findByText("Existing chat")).closest("button")!);

    await waitFor(() => expect(eventsSpy).toHaveBeenCalledWith("run-1", expect.any(Function)));
  });
});
