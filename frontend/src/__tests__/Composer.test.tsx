import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../Composer";
import { api, type PermissionPolicy } from "../api";

describe("Composer project tool permissions", () => {
  afterEach(() => vi.restoreAllMocks());

  it("persists the project policy and applies it to later messages without per-message selection", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    let policy: PermissionPolicy = {
      workspace_scope: "project",
      workspace_read: "approval",
      workspace_write: "approval",
      shell_execute: "deny",
      network_request: "approval",
      mcp_invoke: "deny",
    };
    vi.spyOn(api, "projectPermissionPolicy").mockImplementation(async () => policy);
    const saveProjectPermissionPolicy = vi.spyOn(api, "saveProjectPermissionPolicy").mockImplementation(async (_projectId, next) => {
      policy = next;
      return next;
    });
    const onSend = vi.fn().mockResolvedValue(undefined);
    render(<Composer
      conversationId="conversation-1"
      project={{ id: "project-1", canonical_path: "C:/workspace/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false }}
      queueCount={0}
      archived={false}
      runActive={false}
      compacting={false}
      cancelling={false}
      canStop={false}
      profiles={[]}
      modelIdsByProfile={{}}
      selectedProfileId=""
      selectedModelId=""
      contextCapabilityKey=""
      modelSelectionDisabled={false}
      conversationRevision="0"
      onSend={onSend}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    const composerInput = screen.getByRole("textbox");
    expect(composerInput).toHaveAttribute("rows", "1");
    fireEvent.change(composerInput, { target: { value: "Read this project" } });
    fireEvent.click(await screen.findByRole("button", { name: "Project tool permission: Request approval" }));
    expect(screen.getByRole("menu", { name: "Project tool permissions" })).toBeInTheDocument();
    expect(screen.queryByText("Apply to future Runs in this project.")).not.toBeInTheDocument();
    expect(screen.queryByText("Next message")).not.toBeInTheDocument();
    expect(screen.queryByText("Demo")).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Full access/ }));
    await waitFor(() => expect(saveProjectPermissionPolicy).toHaveBeenCalledWith("project-1", expect.objectContaining({ workspace_read: "allow" })));
    expect(screen.getByRole("button", { name: "Project tool permission: Full access" })).toHaveClass("full-access");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(onSend).toHaveBeenCalledWith("Read this project", ["workspace.read"]);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Ask first" } });
    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Full access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Request approval/ }));
    await waitFor(() => expect(saveProjectPermissionPolicy).toHaveBeenLastCalledWith("project-1", expect.objectContaining({ workspace_read: "approval" })));
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenLastCalledWith("Ask first", ["workspace.read"]);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Continue without tools" } });
    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Request approval" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Chat only/ }));
    await waitFor(() => expect(saveProjectPermissionPolicy).toHaveBeenLastCalledWith("project-1", expect.objectContaining({ workspace_read: "deny" })));
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenLastCalledWith("Continue without tools", []);
  });
});
