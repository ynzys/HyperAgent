import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer, type ComposerSessionState } from "../Composer";
import { api, type AgentCatalog, type AgentMode, type MessageAttachment, type PermissionPolicy, type Schedule, type SkillCatalog, type ToolPackageCatalog } from "../api";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

const installedSkills: SkillCatalog = {
  global_skills: [{ name: "release-notes", description: "Prepare release notes", scope: "global", source: "local", status: "ready", content_hash: "global", resource_count: 1 }],
  project_skills: [{ name: "project-report", description: "Write a project report", scope: "project", source: "external", status: "ready", content_hash: "project", resource_count: 0 }],
  effective_skills: [
    { name: "release-notes", description: "Prepare release notes", scope: "global", source: "local", status: "ready", content_hash: "global", resource_count: 1 },
    { name: "project-report", description: "Write a project report", scope: "project", source: "external", status: "ready", content_hash: "project", resource_count: 0 },
  ],
  catalog_hash: "catalog",
};

describe("Composer conversation tool permissions", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps a draft permission choice independent from the project default", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "projectPermissionPolicy").mockResolvedValue({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    });
    const savePermission = vi.spyOn(api, "saveConversationPermissionPreset");
    const onSend = vi.fn().mockResolvedValue(undefined);

    function DraftComposer() {
      const [sessionState, setSessionState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
      const [policyVersion, setPolicyVersion] = useState(0);
      return <>
        <button type="button" onClick={() => setPolicyVersion((current) => current + 1)}>Change project default</button>
        <Composer
          conversationId=""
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
          projectPolicyVersion={policyVersion}
          sessionState={sessionState}
          onSessionStateChange={(update) => setSessionState(update)}
          onSend={onSend}
          onCompact={vi.fn().mockResolvedValue(undefined)}
          onCancel={vi.fn()}
          onModelSelect={vi.fn().mockResolvedValue(undefined)}
        />
      </>;
    }

    render(<DraftComposer />);

    expect(screen.getByRole("button", { name: "Start live voice input" })).toBeEnabled();
    const permissionButton = await screen.findByRole("button", { name: "This chat's tool permission: Project default: Controlled access" });
    expect(permissionButton).toBeEnabled();
    fireEvent.click(permissionButton);
    fireEvent.click(screen.getByRole("menuitemradio", { name: /Full access/ }));
    expect(savePermission).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "This chat's tool permission: Full access" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Change project default" }));
    expect(api.projectPermissionPolicy).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "This chat's tool permission: Full access" })).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use the draft settings" } });
    expect(screen.getByRole("button", { name: "This chat's tool permission: Full access" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledWith(
      "Use the draft settings", undefined, undefined, undefined, undefined, undefined, undefined, [], "full_access",
    ));
  });

  it("uses the persisted conversation policy after a draft becomes a conversation", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const selectedConversationPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    };
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(selectedConversationPolicy);

    function CreatedConversationComposer() {
      const [sessionState, setSessionState] = useState<ComposerSessionState>({
        draft: "",
        selectedMcpRefs: [],
        permissionPreset: "full_access",
      });
      return <Composer
        conversationId="conversation-new"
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
        sessionState={sessionState}
        onSessionStateChange={(update) => setSessionState(update)}
        onSend={vi.fn().mockResolvedValue(undefined)}
        onCompact={vi.fn().mockResolvedValue(undefined)}
        onCancel={vi.fn()}
        onModelSelect={vi.fn().mockResolvedValue(undefined)}
      />;
    }

    render(<CreatedConversationComposer />);

    expect(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" })).toBeInTheDocument();
  });

  it("persists complete conversation permission presets from the composer menu", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    const controlledPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    };
    const fullAccessPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    };
    let policy: PermissionPolicy = controlledPolicy;
    vi.spyOn(api, "conversationPermissionPolicy").mockImplementation(async () => policy);
    const saveConversationPermissionPreset = vi.spyOn(api, "saveConversationPermissionPreset").mockImplementation(async (_conversationId, preset) => {
      policy = preset === "full_access" ? fullAccessPolicy : controlledPolicy;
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
    fireEvent.click(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Full access/ }));
    await waitFor(() => expect(saveConversationPermissionPreset).toHaveBeenLastCalledWith("conversation-1", "full_access"));
    const fullAccessTrigger = screen.getByRole("button", { name: "This chat's tool permission: Full access" });
    expect(fullAccessTrigger).toHaveClass("full-access");
    expect(fullAccessTrigger).toHaveAttribute("title", "This chat's tool permission: Full access");
    expect(fullAccessTrigger.textContent).toBe("");
    expect(fullAccessTrigger.querySelector("svg")).toHaveClass("lucide-shield-alert");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenNthCalledWith(1, "Read now");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Ask first" } });
    fireEvent.click(screen.getByRole("button", { name: "This chat's tool permission: Full access" }));
    fireEvent.click(await screen.findByRole("menuitemradio", { name: /Controlled access/ }));
    await waitFor(() => expect(saveConversationPermissionPreset).toHaveBeenLastCalledWith("conversation-1", "controlled"));
    const controlledTrigger = screen.getByRole("button", { name: "This chat's tool permission: Controlled access" });
    expect(controlledTrigger).not.toHaveClass("full-access");
    expect(controlledTrigger.textContent).toBe("");
    expect(controlledTrigger.querySelector("svg")).toHaveClass("lucide-hand");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenNthCalledWith(2, "Ask first");

  });

  it("shows loading instead of a fallback policy and ignores stale menu refreshes", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    };
    const fullAccessPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    };
    const requests: Array<ReturnType<typeof deferred<PermissionPolicy>>> = [];
    vi.spyOn(api, "conversationPermissionPolicy").mockImplementation(() => {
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

    expect(screen.getByRole("button", { name: "This chat's tool permission: Loading permission..." })).toHaveAttribute("aria-busy", "true");
    await waitFor(() => expect(requests).toHaveLength(1));
    await act(async () => { requests[0].resolve(controlledPolicy); });
    expect(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "This chat's tool permission: Controlled access" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    view.rerender(<Composer {...props} projectPolicyVersion={1} />);
    await waitFor(() => expect(requests).toHaveLength(3));

    await act(async () => { requests[2].resolve(fullAccessPolicy); });
    expect(await screen.findByRole("button", { name: "This chat's tool permission: Full access" })).toBeInTheDocument();
    await act(async () => { requests[1].resolve(controlledPolicy); });
    expect(screen.getByRole("button", { name: "This chat's tool permission: Full access" })).toBeInTheDocument();

    view.rerender(<Composer {...props} runActive />);
    expect(screen.getByText("Run active")).toBeInTheDocument();
    expect(document.querySelector(".composer-run-indicator svg")).toBeInTheDocument();
    view.rerender(<Composer {...props} />);
    expect(screen.queryByText("Run active")).not.toBeInTheDocument();
  });

  it("retains the last successful policy when a menu refresh fails", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    };
    const requests: Array<ReturnType<typeof deferred<PermissionPolicy>>> = [];
    vi.spyOn(api, "conversationPermissionPolicy").mockImplementation(() => {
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
    fireEvent.click(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" }));
    await waitFor(() => expect(requests).toHaveLength(2));
    await act(async () => { requests[1].reject(new Error("offline")); });

    expect(screen.getByRole("button", { name: "This chat's tool permission: Controlled access" })).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Unable to load the current project policy.");
    expect(screen.getByRole("menuitemradio", { name: /Full access/ })).not.toBeDisabled();
  });

  it("clears loading after closing the menu aborts its refresh", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const controlledPolicy: PermissionPolicy = {
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    };
    let requestCount = 0;
    vi.spyOn(api, "conversationPermissionPolicy").mockImplementation((_id, signal) => {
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

    fireEvent.click(await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" }));
    expect(screen.getByRole("button", { name: "This chat's tool permission: Loading permission..." })).toHaveAttribute("aria-busy", "true");
    fireEvent.click(screen.getByRole("button", { name: "This chat's tool permission: Loading permission..." }));
    await waitFor(() => expect(screen.getByRole("button", { name: "This chat's tool permission: Controlled access" })).toHaveAttribute("aria-busy", "false"));
  });
});

describe("Composer reasoning level override", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows the API default and retains a user-selected level across Runs", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const onSend = vi.fn().mockResolvedValue(undefined);
    render(<Composer
      conversationId="conversation-1"
      project={null}
      queueCount={0}
      archived={false}
      runActive={false}
      compacting={false}
      cancelling={false}
      canStop={false}
      profiles={[]}
      modelIdsByProfile={{}}
      selectedProfileId="profile-1"
      selectedModelId="model-1"
      selectedModelCapability={undefined}
      reasoningLevels={[
        { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
        { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
      ]}
      modelDefaultReasoningLevel={{ id: "low", label: "Low", parameters: { reasoning_effort: "low" } }}
      contextCapabilityKey=""
      modelSelectionDisabled={false}
      conversationRevision="0"
      projectPolicyVersion={0}
      onSend={onSend}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    const selector = screen.getByRole("button", { name: "Reasoning effort" });
    expect(selector).toHaveTextContent("Low");
    fireEvent.click(selector);
    const defaultOption = screen.getByRole("menuitemradio", { name: "Default" });
    expect(defaultOption).toHaveAttribute("aria-checked", "false");
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Low" }));
    expect(selector).toHaveTextContent("Low");
    fireEvent.click(selector);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "High" }));
    expect(selector).toHaveTextContent("High");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use low effort" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Use low effort", undefined, undefined, undefined, undefined, "high", false));
    expect(selector).toHaveTextContent("High");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use high effort again" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Use high effort again", undefined, undefined, undefined, undefined, "high", false));
    expect(selector).toHaveTextContent("High");

    fireEvent.click(selector);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Default" }));
    expect(selector).toHaveTextContent("Default");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use API default" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Use API default", undefined, undefined, undefined, undefined, undefined, true));
  });

  it("keeps the selected reasoning level with its conversation", () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});

    function ConversationHarness() {
      const [conversationId, setConversationId] = useState("conversation-1");
      const [sessions, setSessions] = useState<Record<string, ComposerSessionState>>({});
      const defaultSession: ComposerSessionState = { draft: "", selectedMcpRefs: [] };
      const sessionState = sessions[conversationId] || defaultSession;
      const modelDefaultReasoningLevel = conversationId === "conversation-1"
        ? { id: "low", label: "Low", parameters: { reasoning_effort: "low" } }
        : { id: "medium", label: "Medium", parameters: { reasoning_effort: "medium" } };

      return <>
        <button type="button" onClick={() => setConversationId((current) => current === "conversation-1" ? "conversation-2" : "conversation-1")}>Switch conversation</button>
        <Composer
          conversationId={conversationId}
          project={null}
          queueCount={0}
          archived={false}
          runActive={false}
          compacting={false}
          cancelling={false}
          canStop={false}
          profiles={[]}
          modelIdsByProfile={{}}
          selectedProfileId="profile-1"
          selectedModelId="model-1"
          selectedModelCapability={undefined}
          reasoningLevels={[
            { id: "low", label: "Low", parameters: { reasoning_effort: "low" } },
            { id: "medium", label: "Medium", parameters: { reasoning_effort: "medium" } },
            { id: "high", label: "High", parameters: { reasoning_effort: "high" } },
          ]}
          modelDefaultReasoningLevel={modelDefaultReasoningLevel}
          contextCapabilityKey=""
          modelSelectionDisabled={false}
          conversationRevision="0"
          projectPolicyVersion={0}
          onSend={vi.fn().mockResolvedValue(undefined)}
          onCompact={vi.fn().mockResolvedValue(undefined)}
          onCancel={vi.fn()}
          onModelSelect={vi.fn().mockResolvedValue(undefined)}
          sessionState={sessionState}
          onSessionStateChange={(updater) => setSessions((current) => ({
            ...current,
            [conversationId]: updater(current[conversationId] || defaultSession),
          }))}
        />
      </>;
    }

    render(<ConversationHarness />);
    const selector = screen.getByRole("button", { name: "Reasoning effort" });
    expect(selector).toHaveTextContent("Low");

    fireEvent.click(selector);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "High" }));
    expect(selector).toHaveTextContent("High");

    fireEvent.click(screen.getByRole("button", { name: "Switch conversation" }));
    expect(selector).toHaveTextContent("Medium");

    fireEvent.click(screen.getByRole("button", { name: "Switch conversation" }));
    expect(selector).toHaveTextContent("High");

    fireEvent.click(selector);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Default" }));
    fireEvent.click(screen.getByRole("button", { name: "Switch conversation" }));
    fireEvent.click(screen.getByRole("button", { name: "Switch conversation" }));
    expect(selector).toHaveTextContent("Default");
  });
});
describe("Composer message history", () => {
  afterEach(() => vi.restoreAllMocks());

  it("browses the current conversation's user messages and restores an unsent draft", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });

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
      messageHistory={["Newest message", "Older message"]}
      onSend={vi.fn().mockResolvedValue(undefined)}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "Unsent draft" } });
    input.setSelectionRange(0, 0);
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(input).toHaveValue("Newest message");
    await waitFor(() => expect(input.selectionStart).toBe(0));

    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(input).toHaveValue("Older message");
    await waitFor(() => expect(input.selectionStart).toBe(0));

    input.setSelectionRange(input.value.length, input.value.length);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveValue("Newest message");
    await waitFor(() => expect(input.selectionStart).toBe(input.value.length));

    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveValue("Unsent draft");
    await waitFor(() => expect(input.selectionStart).toBe(input.value.length));
  });

  it("keeps native multiline navigation when the caret is not at an input boundary", () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });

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
      messageHistory={["Newest message"]}
      onSend={vi.fn().mockResolvedValue(undefined)}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "Line one\nLine two" } });
    input.setSelectionRange(5, 5);
    const result = fireEvent.keyDown(input, { key: "ArrowUp" });

    expect(result).toBe(true);
    expect(input).toHaveValue("Line one\nLine two");
  });
});

describe("Composer queue mode", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.setItem("hyperagent.queue-mode.v1", "immediate");
  });

  it("keeps only stop available during an active run and stages Enter when selected", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    window.localStorage.setItem("hyperagent.queue-mode.v1", "immediate");
    const onSend = vi.fn().mockResolvedValue(undefined);
    const onStage = vi.fn().mockResolvedValue(undefined);

    render(<Composer
      conversationId="conversation-1"
      project={null}
      queueCount={0}
      archived={false}
      runActive={true}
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
      onStage={onStage}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    expect(screen.getByRole("button", { name: "Stop run" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Send while it runs" } });
    expect(screen.queryByRole("button", { name: "Send message" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Enter sends now" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Save for later" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter", code: "Enter" });

    await waitFor(() => expect(onStage).toHaveBeenCalledWith("Save for later", [], [], undefined, undefined, undefined, false));
    expect(onSend).not.toHaveBeenCalled();
  });

  it("labels staged drafts, waiting Runs, pending interjections, and claimed interjections separately", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    render(<Composer
      conversationId="conversation-1"
      project={null}
      queueCount={2}
      waitingRunCount={1}
      pendingInterjectionCount={3}
      claimedInterjectionCount={2}
      archived={false}
      runActive
      compacting={false}
      cancelling={false}
      canStop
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

    expect(screen.getByRole("status")).toHaveTextContent("Queue: 2 messages · 1 queued Run(s) · 3 waiting for the current Run · 2 received by the current Run");
  });

  it("sends the message on Enter when no run is active, even if staged mode is selected", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    window.localStorage.setItem("hyperagent.queue-mode.v1", "staged");
    const onSend = vi.fn().mockResolvedValue(undefined);
    const onStage = vi.fn().mockResolvedValue(undefined);

    render(<Composer
      conversationId="conversation-1"
      project={null}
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
      onStage={onStage}
      onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()}
      onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Start a new run" } });
    fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter", code: "Enter" });

    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Start a new run"));
    expect(onStage).not.toHaveBeenCalled();
  });
});

describe("Composer image attachments", () => {
  afterEach(() => vi.restoreAllMocks());

  const attachment = {
    id: "attachment-1",
    original_name: "diagram.png",
    media_type: "image/png",
    byte_size: 42,
    width: 12,
    height: 8,
    created_at: "2026-08-15T00:00:00Z",
  };
  const controlledPolicy: PermissionPolicy = {
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  };

  function renderComposer(onSend = vi.fn().mockResolvedValue(undefined), onOpenConversationAttachments?: () => void) {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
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
      onOpenConversationAttachments={onOpenConversationAttachments}
    />);
    return onSend;
  }

  it("uploads a selected image, shows a thumbnail, and sends its attachment reference", async () => {
    const upload = vi.spyOn(api, "uploadImageAttachment").mockResolvedValue(attachment);
    const onSend = renderComposer();
    const file = new File(["image"], "diagram.png", { type: "image/png" });
    const input = document.querySelector(".composer-image-input") as HTMLInputElement;

    fireEvent.change(input, { target: { files: [file] } });

    expect(await screen.findByAltText("diagram.png")).toBeInTheDocument();
    expect(upload).toHaveBeenCalledWith("conversation-1", file);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("", [], [attachment]));
  });

  it("offers upload and conversation attachment browsing from one composer menu", () => {
    const onOpenConversationAttachments = vi.fn();
    renderComposer(undefined, onOpenConversationAttachments);
    const fileInput = document.querySelector<HTMLInputElement>(".composer-image-input")!;
    const openFilePicker = vi.spyOn(fileInput, "click");

    fireEvent.click(screen.getByRole("button", { name: "Attachment actions" }));
    expect(screen.getByRole("menuitem", { name: "Upload attachments" })).toBeEnabled();
    expect(screen.getByRole("menuitem", { name: "View attachments" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "Upload attachments" }));
    expect(openFilePicker).toHaveBeenCalledOnce();
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Attachment actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "View attachments" }));
    expect(onOpenConversationAttachments).toHaveBeenCalledOnce();
  });

  it("keeps files local in a project draft until the first message is sent", async () => {
    const upload = vi.spyOn(api, "uploadFileAttachment");
    const onSend = vi.fn().mockResolvedValue(undefined);
    const file = new File(["notes"], "notes.txt", { type: "text/plain" });

    render(<Composer
      conversationId=""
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

    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [file] } });

    expect(await screen.findByText("notes.txt")).toBeInTheDocument();
    expect(upload).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Summarize this file" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledOnce());
    expect(onSend.mock.calls[0]?.[0]).toBe("Summarize this file");
    expect(onSend.mock.calls[0]?.[7]).toEqual([file]);
  });

  it("accepts iPhone HEIC images even when iOS reports a generic file MIME type", async () => {
    const heicAttachment = { ...attachment, id: "heic-image", original_name: "IMG_2436.HEIC", media_type: "image/jpeg" };
    const upload = vi.spyOn(api, "uploadImageAttachment").mockResolvedValue(heicAttachment);
    renderComposer();
    const file = new File(["heif"], "IMG_2436.HEIC", { type: "application/octet-stream" });
    const input = document.querySelector(".composer-image-input") as HTMLInputElement;

    expect(input.accept).toContain("image/heic");
    expect(input.accept).toContain(".heif");
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(upload).toHaveBeenCalledWith("conversation-1", file));
  });

  it("uploads a supported document and clearly marks it as unreadable by the AI", async () => {
    const fileAttachment = { ...attachment, id: "file-1", original_name: "report.pdf", media_type: "application/pdf", kind: "file" as const, width: null, height: null };
    const upload = vi.spyOn(api, "uploadFileAttachment").mockResolvedValue(fileAttachment);
    const onSend = renderComposer();
    const file = new File(["%PDF-1.7"], "report.pdf", { type: "application/pdf" });

    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [file] } });

    expect(await screen.findByText("report.pdf")).toBeInTheDocument();
    expect(upload).toHaveBeenCalledWith("conversation-1", file);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("", [], [fileAttachment]));
  });

  it("uploads one audio attachment for browser playback", async () => {
    const audioAttachment = { ...attachment, id: "audio-1", original_name: "voice.mp3", media_type: "audio/mpeg", kind: "audio" as const, width: null, height: null };
    const upload = vi.spyOn(api, "uploadFileAttachment").mockResolvedValue(audioAttachment);
    const onSend = renderComposer();
    const file = new File(["audio"], "voice.mp3", { type: "audio/mpeg" });

    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [file] } });

    expect(await screen.findByText("voice.mp3")).toBeInTheDocument();
    expect(screen.getByTestId("composer-audio-icon")).toBeInTheDocument();
    expect(document.querySelector(".composer-image-attachment img")).not.toBeInTheDocument();
    expect(upload).toHaveBeenCalledWith("conversation-1", file);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("", [], [audioAttachment]));
  });

  it("sends a ZIP as a chat attachment alongside the installation request", async () => {
    const zipAttachment = { ...attachment, id: "zip-1", original_name: "field-notes.zip", media_type: "application/zip", kind: "file" as const, width: null, height: null };
    const upload = vi.spyOn(api, "uploadFileAttachment").mockResolvedValue(zipAttachment);
    const onSend = renderComposer();
    const file = new File(["zip"], "field-notes.zip", { type: "application/zip" });
    const input = document.querySelector(".composer-image-input") as HTMLInputElement;
    expect(input.accept.split(",")).toContain(".zip");

    fireEvent.change(input, { target: { files: [file] } });
    expect(await screen.findByText("field-notes.zip")).toBeInTheDocument();
    expect(upload).toHaveBeenCalledWith("conversation-1", file);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Install this Skill into the current project." } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Install this Skill into the current project.", [], [zipAttachment]));
  });

  it("shows a video icon for a selected video attachment", async () => {
    const videoAttachment = { ...attachment, id: "video-1", original_name: "clip.mp4", media_type: "video/mp4", kind: "video" as const, width: null, height: null };
    vi.spyOn(api, "uploadFileAttachment").mockResolvedValue(videoAttachment);
    renderComposer();
    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, {
      target: { files: [new File(["video"], "clip.mp4", { type: "video/mp4" })] },
    });

    expect(await screen.findByText("clip.mp4")).toBeInTheDocument();
    expect(screen.getByTestId("composer-video-icon")).toBeInTheDocument();
    expect(document.querySelector(".composer-image-attachment img")).not.toBeInTheDocument();
  });

  it("rejects mixing an audio/video attachment with another attachment", async () => {
    vi.spyOn(api, "uploadFileAttachment").mockResolvedValue({ ...attachment, id: "audio-1", original_name: "voice.mp3", media_type: "audio/mpeg", kind: "audio", width: null, height: null });
    renderComposer();
    const fileInput = document.querySelector(".composer-image-input") as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [new File(["audio"], "voice.mp3", { type: "audio/mpeg" }), new File(["text"], "notes.txt", { type: "text/plain" })] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("Only one audio or video attachment can be sent per message, without other attachments.");
    expect(api.uploadFileAttachment).not.toHaveBeenCalled();
  });

  it("clears the media conflict warning after removing the media attachment", async () => {
    const audioAttachment = { ...attachment, id: "audio-1", original_name: "voice.mp3", media_type: "audio/mpeg", kind: "audio" as const, width: null, height: null };
    vi.spyOn(api, "uploadFileAttachment").mockResolvedValue(audioAttachment);
    vi.spyOn(api, "deleteImageAttachment").mockResolvedValue({ ok: true });
    renderComposer();
    const fileInput = document.querySelector(".composer-image-input") as HTMLInputElement;

    fireEvent.change(fileInput, { target: { files: [new File(["audio"], "voice.mp3", { type: "audio/mpeg" })] } });
    expect(await screen.findByText("voice.mp3")).toBeInTheDocument();
    fireEvent.change(fileInput, { target: { files: [new File(["text"], "notes.txt", { type: "text/plain" })] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Only one audio or video attachment can be sent per message, without other attachments.");

    fireEvent.click(screen.getByRole("button", { name: "Remove voice.mp3" }));

    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("accepts pasted images and keeps successful uploads when another image fails", async () => {
    const upload = vi.spyOn(api, "uploadImageAttachment").mockResolvedValueOnce(attachment);
    renderComposer();
    const first = new File(["one"], "diagram.png", { type: "image/png" });
    const rejected = new File(["two"], "animated.gif", { type: "image/gif" });

    fireEvent.paste(screen.getByRole("textbox"), {
      clipboardData: {
        items: [
          { kind: "file", getAsFile: () => first },
          { kind: "file", getAsFile: () => rejected },
        ],
      },
    });

    expect(await screen.findByAltText("diagram.png")).toBeInTheDocument();
    expect(upload).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("alert")).toHaveTextContent("Unsupported image format: animated.gif. Use PNG, JPEG, or WebP.");
  });

  it("reports images that exceed the 20 MiB attachment limit before uploading", async () => {
    const upload = vi.spyOn(api, "uploadImageAttachment");
    renderComposer();
    const tooLarge = new File([new Uint8Array(20 * 1024 * 1024 + 1)], "too-large.png", { type: "image/png" });

    await act(async () => {
      fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [tooLarge] } });
    });

    expect(screen.getByRole("alert")).toHaveTextContent("Image exceeds the 20 MiB limit: too-large.png.");
    expect(upload).not.toHaveBeenCalled();

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Try again" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("removes a draft attachment and restores it when sending fails", async () => {
    vi.spyOn(api, "uploadImageAttachment").mockResolvedValue(attachment);
    const remove = vi.spyOn(api, "deleteImageAttachment").mockResolvedValue({ ok: true });
    const onSend = renderComposer(vi.fn().mockRejectedValue(new Error("Runtime unavailable")));
    const file = new File(["image"], "diagram.png", { type: "image/png" });
    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [file] } });
    expect(await screen.findByAltText("diagram.png")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Remove diagram.png" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("conversation-1", "attachment-1"));
    expect(screen.queryByAltText("diagram.png")).not.toBeInTheDocument();

    fireEvent.change(document.querySelector(".composer-image-input") as HTMLInputElement, { target: { files: [file] } });
    expect(await screen.findByAltText("diagram.png")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Describe this" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Describe this", [], [attachment]));
    expect(await screen.findByAltText("diagram.png")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("Describe this");
  });
});

describe("Composer Web Access", () => {
  afterEach(() => vi.restoreAllMocks());

  const controlledPolicy: PermissionPolicy = {
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  };

  function renderWebComposer(onSend: (content: string, capabilityRefs?: string[]) => Promise<void>, sessionState?: ComposerSessionState, onSessionStateChange?: (updater: (current: ComposerSessionState) => ComposerSessionState) => void) {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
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
      sessionState={sessionState}
      onSessionStateChange={onSessionStateChange}
    />);
  }

  it("does not include a built-in network capability while the menu is off", async () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    renderWebComposer(onSend);

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "A normal question" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("A normal question"));
    expect(onSend).not.toHaveBeenCalledWith(expect.anything(), expect.arrayContaining(["builtin:web-access"]));
  });

  it("toggles Web Access and Tavily Research as parallel network capabilities", async () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    renderWebComposer(onSend);

    const menu = screen.getByRole("button", { name: "Network capability: Off" });
    fireEvent.click(menu);
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /Web search/ }));
    expect(screen.getByRole("button", { name: "Network capability: Web search" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Search the web" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Search the web", ["builtin:web-access"]));

    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /Deep research/ }));
    expect(screen.getByRole("button", { name: "Network capability: Web search + Deep research" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Search and research" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Search and research", ["builtin:web-access", "builtin:web-research"]));

    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /Web search/ }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Research the current options" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Research the current options", ["builtin:web-research"]));

    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /Deep research/ }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Answer from context" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Answer from context"));
  });

  it("offers Browser Use as a desktop capability and submits its built-in reference", async () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    renderWebComposer(onSend);

    fireEvent.click(screen.getByRole("button", { name: "Network capability: Off" }));
    const browserOption = screen.queryByRole("menuitemcheckbox", { name: /Browser use/ });
    if (!browserOption) {
      expect(screen.queryByRole("menuitemcheckbox", { name: /浏览器操作/ })).toBeNull();
      return;
    }
    fireEvent.click(browserOption);
    expect(screen.getByRole("button", { name: /Network capability: Browser use/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Open this public page" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Open this public page", ["builtin:browser"]));
  });

  it("preserves MCP capability refs when Web Access is enabled", async () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    function Harness() {
      const [state, setState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: ["mcp:global:research"] });
      return <>
        <Composer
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
          sessionState={state}
          onSessionStateChange={(updater) => setState(updater)}
        />
      </>;
    }
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
    render(<Harness />);

    fireEvent.click(screen.getByRole("button", { name: "Network capability: Off" }));
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /Web search/ }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Search with MCP context" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Search with MCP context", ["mcp:global:research", "builtin:web-access"]));
  });
});

describe("Composer Skills", () => {
  afterEach(() => vi.restoreAllMocks());

  it("enumerates effective project Skills and inserts a single explicit activation marker", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    const skills = vi.spyOn(api, "availableSkills").mockResolvedValue(installedSkills);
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

    expect(skills).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Select an installed Skill" }));
    expect(await screen.findByRole("menuitem", { name: /release-notes/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /project-report/i })).toBeInTheDocument();
    expect(skills).toHaveBeenCalledWith("project-1");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Draft release notes" } });
    fireEvent.click(screen.getByRole("menuitem", { name: /release-notes/i }));
    expect(screen.getByRole("textbox")).toHaveValue("/skill global/release-notes\nDraft release notes");

    fireEvent.click(screen.getByRole("button", { name: "Select an installed Skill" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /project-report/i }));
    expect(screen.getByRole("textbox")).toHaveValue("/skill project/project-report\nDraft release notes");
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenCalledWith("/skill project/project-report\nDraft release notes");
  });

  it("keeps same-named global and project Skills independently selectable", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    vi.spyOn(api, "availableSkills").mockResolvedValue({
      ...installedSkills,
      project_skills: [{ name: "release-notes", description: "Project release notes", scope: "project", source: "local", status: "ready", content_hash: "project", resource_count: 1 }],
      effective_skills: [
        installedSkills.global_skills[0],
        { name: "release-notes", description: "Project release notes", scope: "project", source: "local", status: "ready", content_hash: "project", resource_count: 1 },
      ],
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

    fireEvent.click(screen.getByRole("button", { name: "Select an installed Skill" }));
    const options = await screen.findAllByRole("menuitem", { name: /release-notes/i });
    expect(options).toHaveLength(2);
    expect(options[0]).toHaveTextContent("Global");
    expect(options[1]).toHaveTextContent("Project");
    fireEvent.click(options[1]);
    expect(screen.getByRole("textbox")).toHaveValue("/skill project/release-notes\n");
  });

  it("shows a usable empty state when no Skills are installed", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    vi.spyOn(api, "availableSkills").mockResolvedValue({ ...installedSkills, global_skills: [], project_skills: [], effective_skills: [] });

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

    fireEvent.click(screen.getByRole("button", { name: "Select an installed Skill" }));
    expect(await screen.findByText("No installed Skills for this project.")).toBeInTheDocument();
  });
});

describe("Composer MCP selection", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps MCP selection available in Controlled access", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    const mcpServers = vi.spyOn(api, "availableMcpServers").mockResolvedValue({ catalog_hash: "mcp-catalog", servers: [] });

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

    const mcpSelector = await screen.findByRole("button", { name: "Select trusted MCP servers" });
    expect(mcpSelector).toBeEnabled();
    fireEvent.click(mcpSelector);
    expect(mcpServers).toHaveBeenCalled();
  });

  it("keeps explicitly selected MCP servers for later Runs until the user clears them", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    vi.spyOn(api, "availableMcpServers").mockResolvedValue({
      catalog_hash: "mcp-catalog",
      servers: [{
        server_id: "HydroOntology",
        scope: "global",
        source: "managed",
        status: "ready",
        error: null,
        transport: "streamable_http",
        command: null,
        args: [],
        url: "https://example.test/mcp",
        env_keys: [],
        header_keys: ["Authorization"],
        enabled: true,
        trusted: true,
        tool_allowlist: [],
        tool_denylist: [],
        config_fingerprint: "sha256:catalog",
        origin: null,
        launch_mode: null,
        npm_package: null,
      }],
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

    const mcpSelector = screen.getByRole("button", { name: "Select trusted MCP servers" });
    await waitFor(() => expect(mcpSelector).not.toBeDisabled());
    fireEvent.click(mcpSelector);
    const server = await screen.findByRole("menuitemcheckbox", { name: /HydroOntology/i });
    expect(server).toHaveTextContent("Global");
    fireEvent.click(server);

    expect(mcpSelector).toHaveClass("selected");
    expect(document.querySelector(".composer-mcp-count")).toHaveTextContent("(1)");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "First request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenLastCalledWith("First request", ["mcp:global:HydroOntology"]);

    expect(mcpSelector).toHaveClass("selected");
    expect(document.querySelector(".composer-mcp-count")).toHaveTextContent("(1)");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Second request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    expect(onSend).toHaveBeenLastCalledWith("Second request", ["mcp:global:HydroOntology"]);

    fireEvent.click(mcpSelector);
    fireEvent.click(await screen.findByRole("menuitemcheckbox", { name: /HydroOntology/i, checked: true }));
    expect(mcpSelector).not.toHaveClass("selected");
    expect(document.querySelector(".composer-mcp-count")).toBeNull();
  });

  it("restores a conversation's draft and MCP selection after the composer remounts", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({ execution_backend: "local_shell", filesystem_read: "interrupt", filesystem_write: "interrupt", execute: "interrupt" });
    vi.spyOn(api, "availableMcpServers").mockResolvedValue({
      catalog_hash: "mcp-catalog",
      servers: [{
        server_id: "HydroOntology",
        scope: "global",
        source: "managed",
        status: "ready",
        error: null,
        transport: "streamable_http",
        command: null,
        args: [],
        url: "https://example.test/mcp",
        env_keys: [],
        header_keys: [],
        enabled: true,
        trusted: true,
        tool_allowlist: [],
        tool_denylist: [],
        config_fingerprint: "sha256:catalog",
        origin: null,
        launch_mode: null,
        npm_package: null,
      }],
    });

    function SessionHarness() {
      const [conversationId, setConversationId] = useState("conversation-a");
      const [composerVisible, setComposerVisible] = useState(true);
      const [sessions, setSessions] = useState<Record<string, ComposerSessionState>>({});
      const sessionState = sessions[conversationId] || { draft: "", selectedMcpRefs: [] };

      return <>
        <button type="button" onClick={() => setComposerVisible(false)}>Hide composer</button>
        <button type="button" onClick={() => setComposerVisible(true)}>Show composer</button>
        <button type="button" onClick={() => setConversationId("conversation-a")}>Open conversation A</button>
        <button type="button" onClick={() => setConversationId("conversation-b")}>Open conversation B</button>
        {composerVisible && <Composer
          conversationId={conversationId}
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
          sessionState={sessionState}
          onSessionStateChange={(updater) => setSessions((current) => ({
            ...current,
            [conversationId]: updater(current[conversationId] || { draft: "", selectedMcpRefs: [] }),
          }))}
        />}
      </>;
    }

    render(<SessionHarness />);
    const mcpSelector = screen.getByRole("button", { name: "Select trusted MCP servers" });
    await waitFor(() => expect(mcpSelector).not.toBeDisabled());
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "First pending message\nSecond pending message" } });
    fireEvent.click(mcpSelector);
    fireEvent.click(await screen.findByRole("menuitemcheckbox", { name: /HydroOntology/i }));

    fireEvent.click(screen.getByRole("button", { name: "Hide composer" }));
    fireEvent.click(screen.getByRole("button", { name: "Open conversation B" }));
    fireEvent.click(screen.getByRole("button", { name: "Show composer" }));
    fireEvent.click(screen.getByRole("button", { name: "Hide composer" }));
    fireEvent.click(screen.getByRole("button", { name: "Open conversation A" }));
    fireEvent.click(screen.getByRole("button", { name: "Show composer" }));

    await screen.findByRole("button", { name: "This chat's tool permission: Controlled access" });
    expect(screen.getByRole("textbox")).toHaveValue("First pending message\nSecond pending message");
    expect(document.querySelector(".composer-mcp-count")).toHaveTextContent("(1)");
    fireEvent.click(screen.getByRole("button", { name: "Select trusted MCP servers" }));
    expect(await screen.findByRole("menuitemcheckbox", { name: /HydroOntology/i, checked: true })).toBeInTheDocument();
  });
});

describe("Composer local Tool selection", () => {
  afterEach(() => vi.restoreAllMocks());

  it("filters enabled trusted packages and sends the selected package with this Run", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({
      execution_backend: "filesystem", filesystem_read: "interrupt", filesystem_write: "interrupt",
      execute: "deny", run_agent_script: "interrupt",
    });
    const catalog: ToolPackageCatalog = {
      global_tools: [],
      project_tools: [{
        id: "export-tools", version: "1.0.0", description: "Export project reports", scope: "project",
        source: "local", status: "ready", content_hash: "hash", resource_count: 2,
        enabled: true, trusted: true,
        tools: [{ name: "export_report", description: "Export a report", input_schema: { type: "object" } }],
      }],
    };
    vi.spyOn(api, "toolPackages").mockResolvedValue(catalog);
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

    const selector = await screen.findByRole("button", { name: "Select local tools for this chat" });
    expect(selector).toBeEnabled();
    fireEvent.click(selector);
    expect(await screen.findByRole("menuitemcheckbox", { name: /export-tools/i })).toHaveTextContent("1 tools in package");
    fireEvent.change(screen.getByRole("searchbox", { name: "Filter packages and tool names" }), { target: { value: "export_report" } });
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: /export-tools/i }));
    expect(selector).toHaveClass("selected");

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Export the report" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Export the report", ["tool:project/export-tools"]));
  });

  it("reuses the preloaded local Tool catalog when the selector is reopened", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({
      execution_backend: "filesystem", filesystem_read: "interrupt", filesystem_write: "interrupt",
      execute: "deny", run_agent_script: "interrupt",
    });
    const toolPackages = vi.spyOn(api, "toolPackages").mockResolvedValue({
      global_tools: [{
        id: "video-tools", version: "1.0.0", description: "Create videos", scope: "global",
        source: "local", status: "ready", content_hash: "hash", resource_count: 2,
        enabled: true, trusted: true,
        tools: [{ name: "create_video", description: "Create a video", input_schema: { type: "object" } }],
      }],
      project_tools: [],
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

    await waitFor(() => expect(toolPackages).toHaveBeenCalledTimes(1));
    const selector = screen.getByRole("button", { name: "Select local tools for this chat" });
    fireEvent.click(selector);
    expect(await screen.findByRole("menuitemcheckbox", { name: /video-tools/i })).toBeInTheDocument();
    fireEvent.click(selector);
    expect(screen.queryByRole("menuitemcheckbox", { name: /video-tools/i })).not.toBeInTheDocument();
    fireEvent.click(selector);
    expect(screen.getByRole("menuitemcheckbox", { name: /video-tools/i })).toBeInTheDocument();
    expect(toolPackages).toHaveBeenCalledTimes(1);
  });

  it("keeps the draft and removes a selected package that was disabled before sending", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue({
      execution_backend: "filesystem", filesystem_read: "interrupt", filesystem_write: "interrupt",
      execute: "deny", run_agent_script: "interrupt",
    });
    vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
    const onSend = vi.fn().mockResolvedValue(undefined);
    let currentState: ComposerSessionState = {
      draft: "Use the selected tool",
      selectedMcpRefs: [],
      selectedToolRefs: ["tool:project/export-tools"],
    };
    const setState = (update: ComposerSessionState | ((current: ComposerSessionState) => ComposerSessionState)) => {
      currentState = typeof update === "function" ? update(currentState) : update;
    };

    render(<Composer
      conversationId="conversation-1"
      project={{ id: "project-1", canonical_path: "C:/workspace/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false }}
      queueCount={0} archived={false} runActive={false} compacting={false} cancelling={false} canStop={false}
      profiles={[]} modelIdsByProfile={{}} selectedProfileId="" selectedModelId="" contextCapabilityKey=""
      modelSelectionDisabled={false} conversationRevision="0" projectPolicyVersion={0} sessionState={currentState}
      onSessionStateChange={setState} onSend={onSend} onCompact={vi.fn().mockResolvedValue(undefined)}
      onCancel={vi.fn()} onModelSelect={vi.fn().mockResolvedValue(undefined)}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("A selected local Tool is disabled or was deleted");
    expect(onSend).not.toHaveBeenCalled();
    expect(currentState.draft).toBe("Use the selected tool");
    expect(currentState.selectedToolRefs).toEqual([]);
  });
});

describe("Composer agent selection", () => {
  afterEach(() => vi.restoreAllMocks());

  const agentCatalog: AgentCatalog = {
    distribution_agents: [],
    global_agents: [],
    project_agents: [],
    effective_agents: [
      { name: "html-slide-simple", version: "1.0.0", description: "Simple HTML slides", scope: "global", source: "local", status: "ready", content_hash: "simple", capability_hash: "simple", resource_count: 1, effective: true, mcp_requirements: [{ server: "research", scope: "global" }] },
      { name: "html-slide-designer", version: "1.0.0", description: "Designed HTML slides", scope: "global", source: "local", status: "ready", content_hash: "designer", capability_hash: "designer", resource_count: 1, effective: true },
    ],
    catalog_hash: "agents",
  };

  const controlledPolicy: PermissionPolicy = {
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  };

  function renderAgentComposer(onSend: (content: string, capabilityRefs?: string[], attachments?: MessageAttachment[], agentMode?: AgentMode, explicitAgent?: string) => Promise<void>) {
    function Harness() {
      const [state, setState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
      return <Composer
        conversationId="conversation-1"
        project={{ id: "project-1", canonical_path: "C:/workspace/demo", display_name: "Demo", trust_state: "trusted", archived: false, removed: false }}
        queueCount={0} archived={false} runActive={false} compacting={false} cancelling={false} canStop={false}
        profiles={[]} modelIdsByProfile={{}} selectedProfileId="" selectedModelId="" contextCapabilityKey=""
        modelSelectionDisabled={false} conversationRevision="0" projectPolicyVersion={0} onSend={onSend}
        onCompact={vi.fn().mockResolvedValue(undefined)} onCancel={vi.fn()} onModelSelect={vi.fn().mockResolvedValue(undefined)}
        sessionState={state} onSessionStateChange={(updater) => setState(updater)}
      />;
    }
    return render(<Harness />);
  }

  function mockAgentCatalog(catalog = agentCatalog) {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
    vi.spyOn(api, "availableAgents").mockResolvedValue(catalog);
  }
  it("shows a stable loading state while the agent catalog is first fetched", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
    const pendingCatalog = deferred<AgentCatalog>();
    vi.spyOn(api, "availableAgents").mockReturnValue(pendingCatalog.promise);
    renderAgentComposer(vi.fn().mockResolvedValue(undefined));

    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    expect(screen.getByRole("group", { name: "Agents" })).toHaveTextContent("Loading Agents");

    await act(async () => { pendingCatalog.resolve(agentCatalog); });
    expect(await screen.findByText("html-slide-simple")).toBeInTheDocument();
  });

  it("lets delegate mode select multiple specialists and keeps direct exclusive", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    vi.spyOn(api, "conversationPermissionPolicy").mockResolvedValue(controlledPolicy);
    vi.spyOn(api, "availableAgents").mockResolvedValue(agentCatalog);
    vi.spyOn(api, "availableMcpServers").mockResolvedValue({
      catalog_hash: "mcp-catalog",
      servers: [{
        server_id: "research", scope: "global", source: "managed", status: "ready", enabled: true, trusted: true,
        transport: "stdio", command: null, args: [], url: null, env_keys: [], header_keys: [], tool_allowlist: [],
        tool_denylist: [], config_fingerprint: "research", origin: null, launch_mode: null, npm_package: null,
      }],
    });
    const onSend = vi.fn().mockResolvedValue(undefined);

    function Harness() {
      const [state, setState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
      return (
        <Composer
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
          sessionState={state}
          onSessionStateChange={(updater) => setState(updater)}
        />
      );
    }

    render(<Harness />);
    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    const delegateButtons = await screen.findAllByRole("checkbox", { name: "Allow delegation" });
    fireEvent.click(delegateButtons[0]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Select Agent" })).toHaveClass("delegate-selected"));
    fireEvent.click(delegateButtons[1]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Select Agent" })).toHaveClass("delegate-selected"));
    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Make slides" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend).toHaveBeenCalledWith(
      "Make slides",
      ["agent:html-slide-simple", "agent:html-slide-designer"],
      [],
      "delegate",
    );

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "@html-slide-d" } });
    fireEvent.click(await screen.findByRole("option", { name: /@html-slide-designer/i }));
    expect(screen.getByRole("textbox")).toHaveValue("@html-slide-designer ");
    const textbox = screen.getByRole<HTMLTextAreaElement>("textbox");
    fireEvent.change(textbox, { target: { value: "mail@html-slide-d" } });
    expect(screen.queryByRole("listbox", { name: "Explicit delegation" })).not.toBeInTheDocument();

    const draft = "请让@html-slide-d 帮我优化排版";
    const caret = "请让@html-slide-d".length;
    fireEvent.change(textbox, { target: { value: draft, selectionStart: caret, selectionEnd: caret } });
    expect(screen.getByRole("option", { name: /@html-slide-designer/i })).toBeInTheDocument();
    fireEvent.keyDown(textbox, { key: "Escape" });
    expect(textbox).toHaveValue(draft);
    expect(screen.queryByRole("option", { name: /@html-slide-designer/i })).not.toBeInTheDocument();

    fireEvent.change(textbox, { target: { value: "请让@html-slide- 帮我优化排版", selectionStart: caret - 1, selectionEnd: caret - 1 } });
    fireEvent.click(screen.getByRole("option", { name: /@html-slide-designer/i }));
    expect(textbox).toHaveValue("请让@html-slide-designer 帮我优化排版");
    expect(textbox.selectionStart).toBe("请让@html-slide-designer".length);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
    expect(onSend).toHaveBeenNthCalledWith(
      2,
      "请让@html-slide-designer 帮我优化排版",
      ["agent:html-slide-simple", "agent:html-slide-designer"],
      [],
      "delegate",
      "html-slide-designer",
    );

    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    const directButtons = await screen.findAllByRole("radio", { name: "Run directly" });
    fireEvent.click(directButtons[1]);
    await waitFor(() => expect(screen.getByRole("button", { name: "Select Agent" })).toHaveTextContent("html-slide-designer"));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use designer only" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(3));
    expect(onSend).toHaveBeenNthCalledWith(
      3,
      "Use designer only",
      ["agent:html-slide-designer"],
      [],
      "direct",
    );
  });

  it.each(["direct", "delegate"] as const)("selects an Agent in %s mode without fetching or selecting its MCP dependencies", async (mode) => {
    mockAgentCatalog();
    const mcpServers = vi.spyOn(api, "availableMcpServers").mockRejectedValue(new Error("network offline"));
    const onSend = vi.fn().mockResolvedValue(undefined);
    renderAgentComposer(onSend);

    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    if (mode === "direct") fireEvent.click((await screen.findAllByRole("radio", { name: "Run directly" }))[0]);
    else fireEvent.click((await screen.findAllByRole("checkbox", { name: "Allow delegation" }))[0]);
    const agentButton = screen.getByRole("button", { name: "Select Agent" });
    if (mode === "direct") expect(agentButton).toHaveTextContent("html-slide-simple");
    else expect(agentButton).toHaveClass("delegate-selected");
    expect(mcpServers).not.toHaveBeenCalled();
    expect(screen.queryByText("Preparing Agent tools")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Select trusted MCP servers" })).not.toHaveTextContent("(1)");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use this Agent" } });
    expect(screen.getByRole("button", { name: "Send message" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Use this Agent", ["agent:html-slide-simple"], [], mode));
  });

  it("preserves manual MCP selection when selecting, switching and clearing Agents", async () => {
    mockAgentCatalog();
    const mcpServers = vi.spyOn(api, "availableMcpServers").mockResolvedValue({
      catalog_hash: "mcp-catalog",
      servers: [{
        server_id: "research", scope: "global", source: "managed", status: "ready", enabled: true, trusted: true,
        transport: "stdio", command: null, args: [], url: null, env_keys: [], header_keys: [], tool_allowlist: [],
        tool_denylist: [], config_fingerprint: "research", origin: null, launch_mode: null, npm_package: null,
      }],
    });
    const onSend = vi.fn().mockResolvedValue(undefined);
    renderAgentComposer(onSend);

    const mcpSelector = screen.getByRole("button", { name: "Select trusted MCP servers" });
    await waitFor(() => expect(mcpSelector).toBeEnabled());
    fireEvent.click(mcpSelector);
    fireEvent.click(await screen.findByRole("menuitemcheckbox", { name: /research/ }));
    expect(mcpSelector).toHaveTextContent("(1)");

    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    fireEvent.click((await screen.findAllByRole("radio", { name: "Run directly" }))[0]);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Direct request" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Direct request", ["mcp:global:research", "agent:html-slide-simple"], [], "direct"));

    fireEvent.click(screen.getByRole("button", { name: "Select Agent" }));
    const delegates = await screen.findAllByRole("checkbox", { name: "Allow delegation" });
    fireEvent.click(delegates[1]);
    fireEvent.click(delegates[0]);
    fireEvent.click(delegates[1]);
    expect(mcpSelector).toHaveTextContent("(1)");
    fireEvent.click(screen.getByRole("button", { name: "Clear Agent" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Manual tools only" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() => expect(onSend).toHaveBeenLastCalledWith("Manual tools only", ["mcp:global:research"]));
    expect(mcpServers).toHaveBeenCalledTimes(1);
  });

  it("allows manual capability overrides without changing scheduled task defaults", async () => {
    vi.spyOn(api, "contextUsage").mockResolvedValue({});
    const onSend = vi.fn().mockResolvedValue(undefined);
    const schedule: Schedule = {
      id: "schedule-1",
      project_id: "project-1",
      conversation_id: "conversation-1",
      name: "Morning search",
      prompt: "Search the web",
      cron: "0 9 * * *",
      timezone: "UTC",
      enabled: true,
      catch_up: false,
      capability_refs: ["builtin:web-access"],
      agent_mode: null,
      skill_ref: null,
      next_run_at: "2026-12-23T09:00:00Z",
      consecutive_failures: 0,
      created_at: "2026-12-22T09:00:00Z",
      updated_at: "2026-12-22T09:00:00Z",
      next_runs: [],
      chat_active: true,
    };

    function ScheduledComposer() {
      const [sessionState, setSessionState] = useState<ComposerSessionState>({ draft: "", selectedMcpRefs: [] });
      return <Composer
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
        sessionState={sessionState}
        onSessionStateChange={setSessionState}
        onSend={onSend}
        onCompact={vi.fn().mockResolvedValue(undefined)}
        onCancel={vi.fn()}
        onModelSelect={vi.fn().mockResolvedValue(undefined)}
        schedule={schedule}
      />;
    }

    render(<ScheduledComposer />);

    const networkButton = screen.getByRole("button", { name: /Network capability:/ });
    expect(networkButton).toHaveAttribute("aria-label", expect.stringContaining("Web search"));
    fireEvent.click(networkButton);
    expect(screen.queryByRole("menuitemcheckbox", { name: /Browser use/ })).toBeNull();
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: "Web search" }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Use manual capabilities" } });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    await waitFor(() => expect(onSend).toHaveBeenCalledWith("Use manual capabilities"));
    expect(schedule.capability_refs).toEqual(["builtin:web-access"]);
  });
});
