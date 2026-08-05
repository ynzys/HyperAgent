import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../Composer";
import { api, type PermissionPolicy } from "../api";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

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

  it("shows loading instead of a fallback policy and ignores stale menu refreshes", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "deny",
    };
    const fullAccessPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    };
    const requests: Array<ReturnType<typeof deferred<PermissionPolicy>>> = [];
    vi.spyOn(api, "projectPermissionPolicy").mockImplementation(() => {
      const request = deferred<PermissionPolicy>();
      requests.push(request);
      return request.promise;
    });

    const props = {
      conversationId: "conversation-1",
      project: { id: "project-1", canonical_path: "C:/workspace/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false },
      queueCount: 0,
      archived: false,
      runActive: false,
      compacting: false,
      cancelling: false,
      canStop: false,
      profiles: [],
      modelIdsByProfile: {},
      selectedProfileId: "",
      selectedModelId: "",
      contextCapabilityKey: "",
      modelSelectionDisabled: false,
      conversationRevision: "0",
      projectPolicyVersion: 0,
      onSend: vi.fn().mockResolvedValue(undefined),
      onCompact: vi.fn().mockResolvedValue(undefined),
      onCancel: vi.fn(),
      onModelSelect: vi.fn().mockResolvedValue(undefined),
    };
    const view = render(<Composer {...props} />);

    expect(screen.getByRole("button", { name: "Project tool permission: Loading permission..." })).toHaveAttribute("aria-busy", "true");
    await waitFor(() => expect(requests).toHaveLength(1));
    await act(async () => { requests[0].resolve(controlledPolicy); });
    expect(await screen.findByRole("button", { name: "Project tool permission: Controlled access" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Controlled access" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    view.rerender(<Composer {...props} projectPolicyVersion={1} />);
    await waitFor(() => expect(requests).toHaveLength(3));

    await act(async () => { requests[2].resolve(fullAccessPolicy); });
    expect(await screen.findByRole("button", { name: "Project tool permission: Full access" })).toBeInTheDocument();
    await act(async () => { requests[1].resolve(controlledPolicy); });
    expect(screen.getByRole("button", { name: "Project tool permission: Full access" })).toBeInTheDocument();
  });

  it("retains the last successful policy when a menu refresh fails", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "deny",
    };
    const requests: Array<ReturnType<typeof deferred<PermissionPolicy>>> = [];
    vi.spyOn(api, "projectPermissionPolicy").mockImplementation(() => {
      const request = deferred<PermissionPolicy>();
      requests.push(request);
      return request.promise;
    });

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
      onSend={vi.fn().mockResolvedValue(undefined)}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    await waitFor(() => expect(requests).toHaveLength(1));
    await act(async () => { requests[0].resolve(controlledPolicy); });
    fireEvent.click(await screen.findByRole("button", { name: "Project tool permission: Controlled access" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    await act(async () => { requests[1].reject(new Error("offline")); });

    expect(screen.getByRole("button", { name: "Project tool permission: Controlled access" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Unable to load the current project policy.");
    expect(screen.getByRole("menuitemradio", { name: /Project full access/ })).not.toBeDisabled();
  });

  it("clears loading after closing the menu aborts its refresh", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "filesystem",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "deny",
    };
    let requestCount = 0;
    vi.spyOn(api, "projectPermissionPolicy").mockImplementation((_id, signal) => {
      requestCount += 1;
      if (requestCount === 1) return Promise.resolve(controlledPolicy);
      return new Promise<PermissionPolicy>((_resolve, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
      });
    });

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
      onSend={vi.fn().mockResolvedValue(undefined)}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    fireEvent.click(await screen.findByRole("button", { name: "Project tool permission: Controlled access" }));
    expect(screen.getByRole("button", { name: "Project tool permission: Loading permission..." })).toHaveAttribute("aria-busy", "true");
    fireEvent.click(screen.getByRole("button", { name: "Project tool permission: Loading permission..." }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Project tool permission: Controlled access" })).toHaveAttribute("aria-busy", "false"));
  });
});
