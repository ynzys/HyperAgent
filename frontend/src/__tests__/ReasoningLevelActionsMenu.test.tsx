import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { ReasoningLevelActionsMenu } from "../ReasoningLevelActionsMenu";
import type { ReasoningTemplate } from "../ReasoningTemplateManager";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: vi.fn(() => false) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ save: vi.fn() }));

const templates: ReasoningTemplate[] = [
  {
    id: "builtin-deepseek-chat-completions",
    name: "DeepSeek Chat Completions",
    provider: "openai_compatible",
    request_protocol: "chat_completions",
    levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
    is_builtin: true,
  },
  {
    id: "builtin-gpt-chat-completions",
    name: "GPT Chat Completions",
    provider: "openai_compatible",
    request_protocol: "chat_completions",
    levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
    is_builtin: true,
  },
  {
    id: "chat-template",
    name: "Chat levels",
    provider: "openai_compatible",
    request_protocol: "chat_completions",
    levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
  },
  {
    id: "responses-template",
    name: "Responses levels",
    provider: "openai_compatible",
    request_protocol: "responses",
    levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
  },
  {
    id: "anthropic-template",
    name: "Anthropic levels",
    provider: "anthropic",
    request_protocol: "provider_native",
    levels: [{ id: "high", label: "High", parameters: { effort: "high" } }],
  },
];

describe("ReasoningLevelActionsMenu", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows only templates matching the active provider and protocol and imports the selection", () => {
    const onImportTemplate = vi.fn();
    render(<ReasoningLevelActionsMenu
      levels={[]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={templates}
      canManageTemplates
      onImportTemplate={onImportTemplate}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import from template" }));

    expect(screen.getByRole("menuitem", { name: /Chat levels/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /DeepSeek · Chat Completions/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /GPT · Chat Completions/ })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /Responses levels/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /DeepSeek · Responses/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /Anthropic levels/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: /Chat levels/ }));

    expect(onImportTemplate).toHaveBeenCalledWith(templates.find(({ id }) => id === "chat-template"));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("orders template and file actions in the requested sequence", () => {
    render(<ReasoningLevelActionsMenu
      levels={[{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={templates}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));

    expect(screen.getAllByRole("menuitem").map((item) => item.textContent?.trim())).toEqual([
      "Manage templates",
      "Import from template",
      "Save as template",
      "Import levels file",
      "Export levels file",
    ]);
  });

  it("exports the active levels, provider, and protocol as a JSON file", async () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:levels");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const levels = [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }];
    render(<ReasoningLevelActionsMenu
      levels={levels}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Export levels file" }));

    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(createObjectURL.mock.calls[0][0]).toBeInstanceOf(Blob);
    expect(click).toHaveBeenCalledOnce();
    expect((click.mock.contexts[0] as HTMLAnchorElement).download).toBe("reasoning-levels.json");
    expect(JSON.parse(await (createObjectURL.mock.calls[0][0] as Blob).text())).toEqual({
      format: "hyperagent.reasoning-levels",
      version: 1,
      provider: "openai_compatible",
      request_protocol: "chat_completions",
      levels,
    });
  });

  it("offers template management when built-in templates are available", () => {
    const onManageTemplates = vi.fn();
    render(<ReasoningLevelActionsMenu
      levels={[]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[templates[0]]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={onManageTemplates}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Manage templates" }));

    expect(onManageTemplates).toHaveBeenCalledOnce();
  });

  it("imports a compatible levels file into the current draft", async () => {
    const onImportLevels = vi.fn();
    const { container } = render(<ReasoningLevelActionsMenu
      levels={[{ id: "low", label: "Low", parameters: { reasoning_effort: "low" } }]}
      provider="openai_compatible"
      requestProtocol="responses"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={onImportLevels}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);
    const importedLevels = [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }];
    const file = new File([""], "reasoning-levels.json", { type: "application/json" });
    Object.defineProperty(file, "text", {
      value: async () => JSON.stringify({
        format: "hyperagent.reasoning-levels",
        version: 1,
        provider: "openai_compatible",
        request_protocol: "responses",
        levels: importedLevels,
      }),
    });

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import levels file" }));
    const input = container.querySelector<HTMLInputElement>("input[type=file]");
    expect(input).not.toBeNull();
    fireEvent.change(input!, { target: { files: [file] } });

    await waitFor(() => expect(onImportLevels).toHaveBeenCalledWith(importedLevels));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("rejects a levels file for another protocol without changing the current draft", async () => {
    const onImportLevels = vi.fn();
    const { container } = render(<ReasoningLevelActionsMenu
      levels={[{ id: "low", label: "Low", parameters: { reasoning_effort: "low" } }]}
      provider="openai_compatible"
      requestProtocol="responses"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={onImportLevels}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);
    const file = new File([""], "reasoning-levels.json", { type: "application/json" });
    Object.defineProperty(file, "text", {
      value: async () => JSON.stringify({
        format: "hyperagent.reasoning-levels",
        version: 1,
        provider: "openai_compatible",
        request_protocol: "chat_completions",
        levels: [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }],
      }),
    });

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import levels file" }));
    fireEvent.change(container.querySelector("input[type=file]")!, { target: { files: [file] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("The levels file is invalid, uses an unsupported version, or does not match the active provider protocol.");
    expect(onImportLevels).not.toHaveBeenCalled();
  });

  it("rejects level files with IDs that the backend will not accept", async () => {
    const onImportLevels = vi.fn();
    const { container } = render(<ReasoningLevelActionsMenu
      levels={[]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={onImportLevels}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);
    const file = new File([""], "reasoning-levels.json", { type: "application/json" });
    Object.defineProperty(file, "text", {
      value: async () => JSON.stringify({
        format: "hyperagent.reasoning-levels",
        version: 1,
        provider: "openai_compatible",
        request_protocol: "chat_completions",
        levels: [{ id: " high ", label: "High", parameters: { reasoning_effort: "high" } }],
      }),
    });

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import levels file" }));
    fireEvent.change(container.querySelector("input[type=file]")!, { target: { files: [file] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("The levels file is invalid, uses an unsupported version, or does not match the active provider protocol.");
    expect(onImportLevels).not.toHaveBeenCalled();
  });

  it("rejects level files that exceed the backend limit of 32 levels", async () => {
    const onImportLevels = vi.fn();
    const { container } = render(<ReasoningLevelActionsMenu
      levels={[]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={onImportLevels}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);
    const file = new File([""], "reasoning-levels.json", { type: "application/json" });
    const levels = Array.from({ length: 33 }, (_, index) => ({
      id: `level-${index + 1}`,
      label: `Level ${index + 1}`,
      parameters: { reasoning_effort: "medium" },
    }));
    Object.defineProperty(file, "text", {
      value: async () => JSON.stringify({
        format: "hyperagent.reasoning-levels",
        version: 1,
        provider: "openai_compatible",
        request_protocol: "chat_completions",
        levels,
      }),
    });

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Import levels file" }));
    fireEvent.change(container.querySelector("input[type=file]")!, { target: { files: [file] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("The levels file is invalid, uses an unsupported version, or does not match the active provider protocol.");
    expect(onImportLevels).not.toHaveBeenCalled();
  });

  it("prevents exporting level drafts that the backend cannot persist", async () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:invalid-levels");
    render(<ReasoningLevelActionsMenu
      levels={[{ id: "high level", label: "High", parameters: { reasoning_effort: "high" } }]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Export levels file" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The current levels contain an unsupported ID, name, or parameter and cannot be exported.");
    expect(createObjectURL).not.toHaveBeenCalled();
  });

  it("uses the native desktop export command for the levels JSON", async () => {
    vi.mocked(isTauri).mockReturnValue(true);
    vi.mocked(invoke).mockResolvedValue(true);
    const levels = [{ id: "high", label: "High", parameters: { reasoning_effort: "high" } }];
    render(<ReasoningLevelActionsMenu
      levels={levels}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={[]}
      canManageTemplates
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Export levels file" }));

    await waitFor(() => expect(invoke).toHaveBeenCalledWith("export_json_file", {
      fileName: "reasoning-levels.json",
      title: "Export levels file",
      content: JSON.stringify({
        format: "hyperagent.reasoning-levels",
        version: 1,
        provider: "openai_compatible",
        request_protocol: "chat_completions",
        levels,
      }, null, 2),
    }));
  });

  it("keeps ordinary Web users on template-use actions and hides file and management actions", () => {
    render(<ReasoningLevelActionsMenu
      levels={[]}
      provider="openai_compatible"
      requestProtocol="chat_completions"
      templates={templates}
      canManageTemplates={false}
      onImportTemplate={vi.fn()}
      onImportLevels={vi.fn()}
      onManageTemplates={vi.fn()}
      onSaveAsTemplate={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Reasoning level actions" }));

    expect(screen.getByRole("menuitem", { name: "Import from template" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Import levels file" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Export levels file" })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "New template" })).not.toBeInTheDocument();
  });
});
