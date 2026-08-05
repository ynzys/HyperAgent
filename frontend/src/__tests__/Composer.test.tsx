import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../Composer";
import { api, type PermissionPolicy } from "../api";

describe("Composer project tool permissions", () => {
  afterEach(() => vi.restoreAllMocks());

  it("persists complete project permission presets from the composer menu", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    const controlledPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "deny",
    };
    const projectFullPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "deny",
    };
    const fullAccessPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    };
    const chatOnlyPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "deny",
      filesystem_write: "deny",
      execute: "deny",
    };

    let policy: PermissionPolicy = controlledPolicy;
    vi.spyOn(api, "projectPermissionPolicy").mockImplementation(async () => policy);
    const saveProjectPermissionPreset = vi.spyOn(api, "saveProjectPermissionPreset").mockImplementation(async (_projectId, preset) => {
      policy = preset === "full_access" ? fullAccessPolicy : preset === "project_full" ? projectFullPolicy : preset === "chat_only" ? chatOnlyPolicy : controlledPolicy;
      return policy;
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
      projectPolicyVersion={0}
      onSend={onSend}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    const composerInput = screen.getByRole("textbox");
    expect(composerInput).toHaveAttribute("rows", "1");
    expect(composerInput).toHaveStyle({ height: "64px" });

    fireEvent.change(composerInput, { target: { value: "Read now" } });
    fireEvent.click(await screen.findByRole("button", { name: "Project tool permission: Controlled access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Project full access/ }));
    await waitFor(() => expect(saveProjectPermissionPreset).toHaveBeenLastCalledWith("project-1", "project_full"));
    expect(screen.getByRole("button", { name: "Project tool permission: Project full access" })).not.toHaveClass("full-access");

    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Project full access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Full access/ }));
    await waitFor(() => expect(saveProjectPermissionPreset).toHaveBeenLastCalledWith("project-1", "full_access"));
    expect(screen.getByRole("button", { name: "Project tool permission: Full access" })).toHaveClass("full-access");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenNthCalledWith(1, "Read now");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Ask first" } });
    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Full access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Controlled access/ }));
    await waitFor(() => expect(saveProjectPermissionPreset).toHaveBeenLastCalledWith("project-1", "controlled"));
    expect(screen.getByRole("button", { name: "Project tool permission: Controlled access" })).not.toHaveClass("full-access");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenNthCalledWith(2, "Ask first");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Continue without tools" } });
    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Controlled access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Chat only/ }));
    await waitFor(() => expect(saveProjectPermissionPreset).toHaveBeenLastCalledWith("project-1", "chat_only"));
    expect(screen.getByRole("button", { name: "Project tool permission: Chat only" })).not.toHaveClass("full-access");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenNthCalledWith(3, "Continue without tools");
  });
});
