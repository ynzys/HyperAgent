import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { invoke, isTauri } from "@tauri-apps/api/core";
import type { ReactElement } from "react";
import { api } from "../api";
import { ReasoningTemplateManager, type ReasoningTemplate } from "../ReasoningTemplateManager";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: vi.fn(() => false) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ save: vi.fn() }));

const storageKey = "hyperagent.reasoning-templates.v1";
const builtInTemplates: ReasoningTemplate[] = [
  { id: "builtin-deepseek-chat-completions", name: "DeepSeek Chat Completions", provider: "openai_compatible", request_protocol: "chat_completions", is_builtin: true, levels: ["none", "low", "high", "max"].map((effort) => ({ id: effort, label: effort, parameters: { reasoning_effort: effort } })) },
  { id: "builtin-deepseek-responses", name: "DeepSeek Responses", provider: "openai_compatible", request_protocol: "responses", is_builtin: true, levels: ["none", "low", "high", "max"].map((effort) => ({ id: effort, label: effort, parameters: { reasoning: { effort } } })) },
  { id: "builtin-gpt-chat-completions", name: "GPT Chat Completions", provider: "openai_compatible", request_protocol: "chat_completions", is_builtin: true, levels: ["none", "low", "medium", "high", "xhigh"].map((effort) => ({ id: effort, label: effort, parameters: { reasoning_effort: effort } })) },
  { id: "builtin-gpt-responses", name: "GPT Responses", provider: "openai_compatible", request_protocol: "responses", is_builtin: true, levels: ["none", "low", "medium", "high", "xhigh"].map((effort) => ({ id: effort, label: effort, parameters: { reasoning: { effort } } })) },
  { id: "builtin-gemini", name: "Gemini", provider: "google_genai", request_protocol: "provider_native", is_builtin: true, shared_parameters: { include_thoughts: true }, levels: ["minimal", "low", "medium", "high", "xhigh"].map((thinking_level) => ({ id: thinking_level, label: thinking_level, parameters: { thinking_level } })) },
  { id: "builtin-claude", name: "Claude", provider: "anthropic", request_protocol: "provider_native", is_builtin: true, shared_parameters: { thinking: { type: "adaptive", display: "summarized" } }, levels: ["low", "medium", "high", "xhigh", "max"].map((effort) => ({ id: effort, label: effort, parameters: { output_config: { effort } } })) },
];

function templateFile(template: unknown) {
  const file = new File([""], "reasoning-template.json", { type: "application/json" });
  Object.defineProperty(file, "text", {
    value: async () => JSON.stringify({ format: "hyperagent.reasoning-template", version: 1, template }),
  });
  return file;
}

async function renderManager(element: ReactElement) {
  const view = render(element);
  await waitFor(() => expect(screen.getByRole("button", { name: "Save template" })).toBeEnabled());
  return view;
}

describe("ReasoningTemplateManager", () => {
  beforeEach(() => {
    vi.spyOn(api, "reasoningTemplates").mockImplementation(async () => ({
      templates: JSON.parse(localStorage.getItem(storageKey) || "[]"),
    }));
    vi.spyOn(api, "saveReasoningTemplates").mockImplementation(async (templates) => {
      localStorage.setItem(storageKey, JSON.stringify(templates));
      return { templates };
    });
  });

  afterEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    vi.mocked(isTauri).mockReturnValue(false);
    vi.restoreAllMocks();
  });

  it("shows read-only built-in presets separately from saved custom templates", async () => {
    const customTemplate = {
      id: "custom-deepseek",
      name: "DeepSeekV4-Responses",
      provider: "openai_compatible" as const,
      request_protocol: "responses" as const,
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    };
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates, customTemplate] });

    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    const library = screen.getByRole("complementary", { name: "Reasoning templates" });
    expect(within(library).getByRole("heading", { name: "Built-in presets" })).toBeInTheDocument();
    expect(within(library).getByText("DeepSeek · Responses")).toBeInTheDocument();
    expect(within(library).getByText("GPT · Responses")).toBeInTheDocument();
    expect(within(library).getByText("DeepSeekV4-Responses")).toBeInTheDocument();
    expect(within(library).queryByText("Built-in", { exact: true })).not.toBeInTheDocument();
    expect(within(library).queryByText("No templates yet. Create one or import a JSON file.")).not.toBeInTheDocument();
    const responsesPreset = within(library).getByText("DeepSeek · Responses").closest(".reasoning-template-builtin-item");
    expect(responsesPreset).not.toBeNull();
    expect(within(responsesPreset as HTMLElement).getByRole("button", { name: "DeepSeek · Responses" })).toBeInTheDocument();
    expect(within(responsesPreset as HTMLElement).queryByRole("button", { name: "View preset" })).not.toBeInTheDocument();
    expect(within(responsesPreset as HTMLElement).getByRole("button", { name: "Copy and edit" }).querySelector("svg.lucide-copy-plus")).not.toBeNull();
    expect(within(library).getAllByText("Custom", { exact: false }).length).toBeGreaterThanOrEqual(1);
  });

  it("opens a read-only preview when viewing a built-in preset", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="chat_completions" onClose={vi.fn()} />);

    const deepseekPreset = screen.getByText("DeepSeek · Chat Completions").closest(".reasoning-template-builtin-item");
    expect(deepseekPreset).not.toBeNull();
    fireEvent.click(within(deepseekPreset as HTMLElement).getByRole("button", { name: "DeepSeek · Chat Completions" }));

    expect(screen.getByRole("heading", { name: "DeepSeek · Chat Completions" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Reasoning levels.*4/ })).toBeDisabled();
    const highLevel = screen.getByRole("region", { name: "Reasoning level 3" });
    expect(within(highLevel).getByLabelText("Provider parameter")).toHaveValue("reasoning_effort");
    expect(within(highLevel).getByLabelText("Parameter value")).toHaveValue("high");
    const presetPreview = document.querySelector(".reasoning-template-preview");
    expect(presetPreview).not.toBeNull();
    expect(within(presetPreview as HTMLElement).queryByRole("button", { name: "Copy and edit" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Template name")).toBeDisabled();
    expect(screen.getAllByLabelText("ID")).toHaveLength(4);
    screen.getAllByLabelText("ID").forEach((input) => expect(input).toBeDisabled());
    expect(screen.queryByRole("button", { name: "Save template" })).not.toBeInTheDocument();
  });

  it("restores an edited built-in preset from the current server default", async () => {
    const editedGemini = {
      ...builtInTemplates.find((template) => template.id === "builtin-gemini")!,
      shared_parameters: { include_thoughts: false },
      builtin_modified: true,
    };
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates.filter((template) => template.id !== "builtin-gemini"), editedGemini] });
    vi.spyOn(api, "restoreReasoningTemplate").mockResolvedValue({
      template: { ...builtInTemplates.find((template) => template.id === "builtin-gemini")!, builtin_modified: false },
    });

    await renderManager(<ReasoningTemplateManager provider="google_genai" requestProtocol="provider_native" onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Gemini" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore current preset" }));

    await waitFor(() => expect(api.restoreReasoningTemplate).toHaveBeenCalledWith("builtin-gemini"));
    expect(screen.getByRole("region", { name: "Gemini shared parameters" })).toHaveTextContent("true");
    expect(screen.queryByRole("button", { name: "Restore current preset" })).not.toBeInTheDocument();
  });

  it("updates provider and protocol fields when switching built-in previews", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="chat_completions" onClose={vi.fn()} />);

    const providerSelect = screen.getByLabelText("Provider type");
    const protocolSelect = screen.getByLabelText("Request protocol");
    fireEvent.click(screen.getByRole("button", { name: "DeepSeek · Chat Completions" }));
    expect(providerSelect).toHaveValue("openai_compatible");
    expect(protocolSelect).toHaveValue("chat_completions");

    fireEvent.click(screen.getByRole("button", { name: "DeepSeek · Responses" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "DeepSeek · Responses" })).toBeInTheDocument());
    expect(screen.getByLabelText("Provider type")).toHaveValue("openai_compatible");
    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");

    fireEvent.click(screen.getByRole("button", { name: "Claude" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Claude" })).toBeInTheDocument());
    expect(screen.getByLabelText("Provider type")).toHaveValue("anthropic");

    fireEvent.click(screen.getByRole("button", { name: "Gemini" }));
    await waitFor(() => expect(screen.getByRole("heading", { name: "Gemini" })).toBeInTheDocument());
    expect(screen.getByLabelText("Provider type")).toHaveValue("google_genai");
  });

  it("shows shared parameters in a built-in preset preview", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="google_genai" requestProtocol="provider_native" onClose={vi.fn()} />);

    const geminiPreset = screen.getAllByText("Gemini", { exact: true })[0].closest(".reasoning-template-builtin-item");
    expect(geminiPreset).not.toBeNull();
    fireEvent.click(within(geminiPreset as HTMLElement).getByRole("button", { name: "Gemini" }));

    expect(screen.getByText("Gemini shared parameters")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Parameter value" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Parameter value" })).toBeDisabled();
  });

  it("keeps an empty Gemini shared-parameter section editable after reopening a preset", async () => {
    const templatesWithoutGeminiSharedParameters = builtInTemplates.map((template) => template.id === "builtin-gemini"
      ? { ...template, shared_parameters: undefined }
      : template);
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: templatesWithoutGeminiSharedParameters });
    await renderManager(<ReasoningTemplateManager provider="google_genai" requestProtocol="provider_native" onClose={vi.fn()} />);

    const geminiPreset = screen.getAllByText("Gemini", { exact: true })[0].closest(".reasoning-template-builtin-item");
    expect(geminiPreset).not.toBeNull();
    fireEvent.click(within(geminiPreset as HTMLElement).getByRole("button", { name: "Edit preset" }));

    const parameters = screen.getByRole("region", { name: "Gemini shared parameters" });
    expect(within(parameters).getByRole("button", { name: "Add parameter" })).toBeEnabled();
    fireEvent.click(within(parameters).getByRole("button", { name: "Add parameter" }));
    expect(within(parameters).getByLabelText("Provider parameter")).toBeInTheDocument();
  });

  it("persists deleting the last Gemini shared parameter and allows adding it again after reopening", async () => {
    const removeEmptySharedParameters = (templates: ReasoningTemplate[]) => templates.map((template) => {
      if (template.shared_parameters && Object.keys(template.shared_parameters).length === 0) {
        const { shared_parameters: _sharedParameters, ...withoutSharedParameters } = template;
        return withoutSharedParameters;
      }
      return template;
    });
    vi.mocked(api.reasoningTemplates).mockImplementation(async () => ({
      templates: JSON.parse(localStorage.getItem(storageKey) || "null") || builtInTemplates,
    }));
    vi.mocked(api.saveReasoningTemplates).mockImplementation(async (templates) => {
      const storedTemplates = removeEmptySharedParameters(templates);
      localStorage.setItem(storageKey, JSON.stringify(storedTemplates));
      return { templates: storedTemplates };
    });

    const firstView = await renderManager(<ReasoningTemplateManager provider="google_genai" requestProtocol="provider_native" onClose={vi.fn()} />);
    const geminiPreset = screen.getAllByText("Gemini", { exact: true })[0].closest(".reasoning-template-builtin-item");
    expect(geminiPreset).not.toBeNull();
    fireEvent.click(within(geminiPreset as HTMLElement).getByRole("button", { name: "Edit preset" }));
    const sharedParameters = screen.getByRole("region", { name: "Gemini shared parameters" });
    fireEvent.click(within(sharedParameters).getByRole("button", { name: "Remove this parameter" }));
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(api.saveReasoningTemplates).toHaveBeenCalledOnce());
    expect(vi.mocked(api.saveReasoningTemplates).mock.calls[0][0].find(({ id }) => id === "builtin-gemini")?.shared_parameters).toEqual({});
    await screen.findByRole("status");
    firstView.unmount();

    await renderManager(<ReasoningTemplateManager provider="google_genai" requestProtocol="provider_native" onClose={vi.fn()} />);
    const reopenedGemini = screen.getAllByText("Gemini", { exact: true })[0].closest(".reasoning-template-builtin-item");
    expect(reopenedGemini).not.toBeNull();
    fireEvent.click(within(reopenedGemini as HTMLElement).getByRole("button", { name: "Edit preset" }));
    const reopenedParameters = screen.getByRole("region", { name: "Gemini shared parameters" });
    expect(within(reopenedParameters).getByRole("button", { name: "Add parameter" })).toBeEnabled();
  });

  it("keeps only the active built-in preset highlighted when switching from preview to edit", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    const claudePreset = screen.getByText("Claude").closest(".reasoning-template-builtin-item");
    const deepseekResponsesPreset = screen.getByText("DeepSeek · Responses").closest(".reasoning-template-builtin-item");
    expect(claudePreset).not.toBeNull();
    expect(deepseekResponsesPreset).not.toBeNull();

    fireEvent.click(within(claudePreset as HTMLElement).getByRole("button", { name: "Claude" }));
    fireEvent.click(within(deepseekResponsesPreset as HTMLElement).getByRole("button", { name: "Edit preset" }));

    expect(claudePreset).not.toHaveClass("selected");
    expect(deepseekResponsesPreset).toHaveClass("selected");
    expect(screen.getByLabelText("Template name")).toHaveValue("DeepSeek Responses");
  });

  it("moves the highlight when opening another preset from an unsaved edit draft", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="chat_completions" onClose={vi.fn()} />);

    const claudePreset = screen.getByText("Claude").closest(".reasoning-template-builtin-item");
    const deepseekPreset = screen.getByText("DeepSeek · Responses").closest(".reasoning-template-builtin-item");
    expect(claudePreset).not.toBeNull();
    expect(deepseekPreset).not.toBeNull();
    fireEvent.click(within(claudePreset as HTMLElement).getByRole("button", { name: "Edit preset" }));
    fireEvent.click(within(deepseekPreset as HTMLElement).getByRole("button", { name: "DeepSeek · Responses" }));

    expect(claudePreset).not.toHaveClass("selected");
    expect(deepseekPreset).toHaveClass("selected");
  });

  it("copies a built-in preset into an editable custom draft", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    const gptResponsesPreset = screen.getByText("GPT · Responses").closest(".reasoning-template-builtin-item");
    expect(gptResponsesPreset).not.toBeNull();
    fireEvent.click(within(gptResponsesPreset as HTMLElement).getByRole("button", { name: "Copy and edit" }));

    expect(await screen.findByLabelText("Template name")).toHaveValue("GPT · Responses (custom)");
    expect(screen.getAllByLabelText("ID")).toHaveLength(5);
    expect(screen.getByRole("button", { name: "Save template" })).toBeEnabled();
    expect(api.saveReasoningTemplates).not.toHaveBeenCalled();
  });

  it("edits and saves a built-in preset without changing its built-in identity", async () => {
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [...builtInTemplates] });
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="chat_completions" onClose={vi.fn()} />);

    const deepseekPreset = screen.getByText("DeepSeek · Chat Completions").closest(".reasoning-template-builtin-item");
    expect(deepseekPreset).not.toBeNull();
    fireEvent.click(within(deepseekPreset as HTMLElement).getByRole("button", { name: "Edit preset" }));
    fireEvent.change(screen.getAllByLabelText("Parameter value")[0], { target: { value: "high" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(api.saveReasoningTemplates).toHaveBeenCalledOnce());
    const savedTemplates = vi.mocked(api.saveReasoningTemplates).mock.calls[0][0];
    const savedBuiltIn = savedTemplates.find(({ id }) => id === "builtin-deepseek-chat-completions");
    expect(savedBuiltIn?.is_builtin).toBe(true);
    expect(savedBuiltIn?.levels).toHaveLength(4);
    expect(savedBuiltIn?.levels[0].parameters).toEqual({ reasoning_effort: "high" });
    expect(await screen.findByRole("status")).toHaveTextContent("Template saved.");
    expect(screen.getByRole("button", { name: "Save template" })).toBeEnabled();
  });

  it("imports, persists, and exports a valid template with protocol and level order intact", async () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:template");
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const { container } = await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);
    const template = {
      name: "GPT Responses",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [
        { id: "low", label: "Low", parameters: { reasoning: { effort: "low", summary: "auto" } } },
        { id: "high", label: "High", parameters: { reasoning: { effort: "high", summary: "auto" } } },
      ],
    };
    const input = container.querySelector<HTMLInputElement>("input[type=file]");
    expect(input).not.toBeNull();
    fireEvent.change(input!, { target: { files: [templateFile(template)] } });

    expect(await screen.findByLabelText("Template name")).toHaveValue("GPT Responses");
    expect(screen.getByText("Imported templates and current levels are saved to the template library when you click “Save template.”")).toBeInTheDocument();
    expect(localStorage.getItem(storageKey)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    const stored = JSON.parse(localStorage.getItem(storageKey) || "[]");
    expect(stored[0].request_protocol).toBe("responses");
    expect(stored[0].levels.map((level: { id: string }) => level.id)).toEqual(["low", "high"]);

    fireEvent.click(await screen.findByRole("button", { name: "Export template" }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalledOnce());
    expect(click).toHaveBeenCalledOnce();
    expect(createObjectURL.mock.calls[0][0]).toBeInstanceOf(Blob);
    const blob = createObjectURL.mock.calls[0][0] as Blob;
    expect(JSON.parse(await blob.text())).toEqual({
      format: "hyperagent.reasoning-template",
      version: 1,
      template: {
        name: "GPT Responses",
        provider: "openai_compatible",
        request_protocol: "responses",
        levels: template.levels,
      },
    });
  });

  it("migrates legacy desktop templates into the persistent Runtime store", async () => {
    const legacyTemplates = [{
      id: "legacy-template",
      name: "Legacy GPT",
      provider: "openai_compatible" as const,
      request_protocol: "responses" as const,
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }];
    localStorage.setItem(storageKey, JSON.stringify(legacyTemplates));
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [] });

    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    expect(await screen.findByLabelText("Template name")).toHaveValue("Legacy GPT");
    await waitFor(() => expect(api.saveReasoningTemplates).toHaveBeenCalledWith(legacyTemplates));
    await waitFor(() => expect(localStorage.getItem(storageKey)).toBeNull());
  });

  it("merges legacy desktop templates into a non-empty Runtime library", async () => {
    const existingTemplate = {
      id: "server-template",
      name: "Existing Responses",
      provider: "openai_compatible" as const,
      request_protocol: "responses" as const,
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    };
    const legacyTemplate = {
      id: "legacy-template",
      name: "Legacy GPT",
      provider: "openai_compatible" as const,
      request_protocol: "responses" as const,
      levels: [{ id: "low", label: "Low", parameters: { reasoning: { effort: "low" } } }],
    };
    localStorage.setItem(storageKey, JSON.stringify([legacyTemplate]));
    vi.mocked(api.reasoningTemplates).mockResolvedValue({ templates: [existingTemplate] });

    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    await waitFor(() => expect(api.saveReasoningTemplates).toHaveBeenCalledWith([existingTemplate, legacyTemplate]));
    await waitFor(() => expect(localStorage.getItem(storageKey)).toBeNull());
    expect(screen.getByRole("button", { name: /Existing Responses/ })).toBeInTheDocument();
  });

  it("blocks saving while a JSON parameter is invalid and saves the corrected value", async () => {
    await renderManager(<ReasoningTemplateManager
      provider="openai_compatible"
      requestProtocol="responses"
      initialLevels={[{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }]}
      onClose={vi.fn()}
    />);
    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "GPT Responses" } });
    fireEvent.change(screen.getByLabelText("Parameter value"), { target: { value: "{ invalid" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter valid JSON before saving.");
    expect(screen.getByRole("button", { name: "Save template" })).toBeDisabled();
    expect(api.saveReasoningTemplates).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Parameter value"), { target: { value: '{ "effort": "low" }' } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Save template" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")[0].levels[0].parameters).toEqual({ reasoning: { effort: "low" } }));
  });

  it("rejects duplicate parameter names without overwriting the existing value", async () => {
    await renderManager(<ReasoningTemplateManager
      provider="openai_compatible"
      requestProtocol="chat_completions"
      initialLevels={[{ id: "high", label: "High", parameters: { reasoning_effort: "high", temperature: 0.4 } }]}
      onClose={vi.fn()}
    />);
    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "GPT Chat" } });
    fireEvent.change(screen.getAllByLabelText("Provider parameter")[1], { target: { value: "reasoning_effort" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("Parameter names must be unique.");
    expect(screen.getByRole("button", { name: "Save template" })).toBeDisabled();

    fireEvent.change(screen.getAllByLabelText("Provider parameter")[1], { target: { value: "max_tokens" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Save template" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")[0].levels[0].parameters).toEqual({ reasoning_effort: "high", max_tokens: 0.4 }));
  });

  it("uses the native desktop export command for the template JSON", async () => {
    vi.mocked(isTauri).mockReturnValue(true);
    vi.mocked(invoke).mockResolvedValue(true);
    localStorage.setItem(storageKey, JSON.stringify([{
      id: "saved-template",
      name: "GPT Responses",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Export template" }));

    await waitFor(() => expect(invoke).toHaveBeenCalledWith("export_json_file", {
      fileName: "GPT-Responses.json",
      title: "Export template",
      content: JSON.stringify({
        format: "hyperagent.reasoning-template",
        version: 1,
        template: {
          name: "GPT Responses",
          provider: "openai_compatible",
          request_protocol: "responses",
          levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
        },
      }, null, 2),
    }));
  });

  it("does not write a template when the desktop save dialog is cancelled", async () => {
    vi.mocked(isTauri).mockReturnValue(true);
    vi.mocked(invoke).mockResolvedValue(false);
    localStorage.setItem(storageKey, JSON.stringify([{
      id: "saved-template",
      name: "GPT Responses",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Export template" }));
    await waitFor(() => expect(invoke).toHaveBeenCalledOnce());
    expect(invoke).toHaveBeenCalledWith("export_json_file", expect.any(Object));
  });

  it("refuses to export a saved template after its draft becomes invalid", async () => {
    const createObjectURL = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:invalid-template");
    localStorage.setItem(storageKey, JSON.stringify([{
      id: "saved-template",
      name: "Valid template",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Remove this reasoning level" }));
    fireEvent.click(screen.getByRole("button", { name: "Export template" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Add at least one reasoning level.");
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toHaveLength(1);
  });

  it("keeps templates saved under the earlier 100-level limit when another template is saved", async () => {
    const previousTemplate = {
      id: "legacy-template",
      name: "Legacy template",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: Array.from({ length: 33 }, (_, index) => ({
        id: `level-${index + 1}`,
        label: `Level ${index + 1}`,
        parameters: { reasoning: { effort: "medium" } },
      })),
    };
    localStorage.setItem(storageKey, JSON.stringify([previousTemplate]));
    await renderManager(<ReasoningTemplateManager
      provider="openai_compatible"
      requestProtocol="responses"
      initialLevels={[{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }]}
      initialName="New template"
      onClose={vi.fn()}
    />);

    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toHaveLength(2));
    const stored = JSON.parse(localStorage.getItem(storageKey) || "[]");
    expect(stored[0].id).toBe("legacy-template");
    expect(stored[0].levels).toHaveLength(33);
  });

  it("confirms deletion using the saved template name when its draft has been renamed", async () => {
    localStorage.setItem(storageKey, JSON.stringify([{
      id: "saved-template",
      name: "Saved name",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Unsaved rename" } });
    fireEvent.click(screen.getByRole("button", { name: "Delete template" }));

    expect(screen.getByRole("alertdialog", { name: "Delete template" })).toHaveTextContent("Delete the template “Saved name”?");
  });

  it("confirms deletion in a themed dialog and removes only the selected duplicate name", async () => {
    localStorage.setItem(storageKey, JSON.stringify([
      {
        id: "first-template",
        name: "Shared name",
        provider: "openai_compatible",
        request_protocol: "responses",
        levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
      },
      {
        id: "second-template",
        name: "Shared name",
        provider: "openai_compatible",
        request_protocol: "responses",
        levels: [{ id: "low", label: "Low", parameters: { reasoning: { effort: "low" } } }],
      },
    ]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Delete template" }));
    const confirmation = screen.getByRole("alertdialog", { name: "Delete template" });
    expect(confirmation).toHaveTextContent("Delete the template “Shared name”?");
    fireEvent.click(within(confirmation).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toHaveLength(1));
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")[0].id).toBe("second-template");
    expect(screen.getAllByRole("button", { name: /Shared name/ })).toHaveLength(1);
    expect(screen.getByLabelText("Template name")).toHaveValue("Shared name");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("enters a blank new-template draft after deleting the last saved template", async () => {
    localStorage.setItem(storageKey, JSON.stringify([{
      id: "only-template",
      name: "Only template",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }]));
    await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Delete template" }));
    const confirmation = screen.getByRole("alertdialog", { name: "Delete template" });
    fireEvent.click(within(confirmation).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toEqual([]));
    expect(screen.getByLabelText("Template name")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Save template" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete template" })).not.toBeInTheDocument();
  });

  it("rejects invalid parameter names and leaves existing templates untouched", async () => {
    const existing = [{
      id: "saved-template",
      name: "Existing",
      provider: "openai_compatible",
      request_protocol: "chat_completions",
      levels: [{ id: "medium", label: "Medium", parameters: { reasoning_effort: "medium" } }],
    }];
    localStorage.setItem(storageKey, JSON.stringify(existing));
    const { container } = await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="chat_completions" onClose={vi.fn()} />);
    expect(screen.getByLabelText("Template name")).toHaveValue("Existing");
    fireEvent.click(screen.getByRole("button", { name: "Import JSON template" }));
    const input = container.querySelector<HTMLInputElement>("input[type=file]");
    fireEvent.change(input!, { target: { files: [templateFile({
      name: "Invalid",
      provider: "openai_compatible",
      request_protocol: "chat_completions",
      levels: [{ id: "medium", label: "Medium", parameters: { MODEL: "unsafe" } }],
    })] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("The template file is invalid or uses an unsupported version.");
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toEqual(existing);
  });

  it("requires a duplicate imported template to be renamed before it is saved", async () => {
    const existing = [{
      id: "existing-template",
      name: "GPT Responses",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }];
    localStorage.setItem(storageKey, JSON.stringify(existing));
    const { container } = await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);
    const importedTemplate = {
      name: " gpt responses ",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "low", label: "Low", parameters: { reasoning: { effort: "low" } } }],
    };
    const input = container.querySelector<HTMLInputElement>("input[type=file]");
    fireEvent.change(input!, { target: { files: [templateFile(importedTemplate)] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("This template name already exists. Change the name before saving.");
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toEqual(existing);
    expect(screen.getByLabelText("Template name")).toHaveValue("gpt responses");
    expect(screen.getByLabelText("Template name")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Template name")).toHaveAttribute("aria-describedby", "reasoning-template-name-error");

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "GPT Responses Low" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toHaveLength(2));
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")[1].name).toBe("GPT Responses Low");
  });

  it("rejects imported templates exceeding the backend level limit", async () => {
    const { container } = await renderManager(<ReasoningTemplateManager provider="openai_compatible" requestProtocol="responses" onClose={vi.fn()} />);
    const input = container.querySelector<HTMLInputElement>("input[type=file]");
    const levels = Array.from({ length: 33 }, (_, index) => ({
      id: `level-${index + 1}`,
      label: `Level ${index + 1}`,
      parameters: { reasoning: { effort: "medium" } },
    }));
    fireEvent.change(input!, { target: { files: [templateFile({
      name: "Too many levels",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels,
    })] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("The template file is invalid or uses an unsupported version.");
    expect(localStorage.getItem(storageKey)).toBeNull();
  });

  it("rejects a duplicate name when saving a new template", async () => {
    const existing = [{
      id: "existing-template",
      name: "GPT Responses",
      provider: "openai_compatible",
      request_protocol: "responses",
      levels: [{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }],
    }];
    localStorage.setItem(storageKey, JSON.stringify(existing));
    await renderManager(<ReasoningTemplateManager
      provider="openai_compatible"
      requestProtocol="responses"
      initialLevels={[{ id: "low", label: "Low", parameters: { reasoning: { effort: "low" } } }]}
      onClose={vi.fn()}
    />);

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "gpt responses" } });
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("This template name already exists. Change the name before saving.");
    expect(screen.getByLabelText("Template name")).toHaveAttribute("aria-invalid", "true");
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toEqual(existing);
  });

  it("opens with current levels when saving the supplier configuration as a template", async () => {
    await renderManager(<ReasoningTemplateManager
      provider="anthropic"
      requestProtocol="provider_native"
      initialLevels={[{ id: "high", label: "High", parameters: { effort: "high" } }]}
      onClose={vi.fn()}
    />);

    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "Claude levels" } });
    expect(screen.getByLabelText("ID")).toHaveValue("high");
    expect(screen.getByLabelText("Provider parameter")).toHaveValue("effort");
    fireEvent.click(screen.getByRole("button", { name: "Save template" }));

    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey) || "[]")).toHaveLength(1));
    expect(JSON.parse(localStorage.getItem(storageKey) || "[]")[0].levels[0].parameters).toEqual({ effort: "high" });
  });

  it("uses the supplied provider and protocol name as the initial template name", async () => {
    await renderManager(<ReasoningTemplateManager
      provider="openai_compatible"
      requestProtocol="responses"
      initialLevels={[{ id: "high", label: "High", parameters: { reasoning: { effort: "high" } } }]}
      initialName="DeepSeek-Responses"
      onClose={vi.fn()}
    />);

    expect(screen.getByLabelText("Template name")).toHaveValue("DeepSeek-Responses");
  });
});
