import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { invoke, isTauri } from "@tauri-apps/api/core";
import type { ReactElement } from "react";
import { api } from "../api";
import { ReasoningTemplateManager } from "../ReasoningTemplateManager";

vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn(), isTauri: vi.fn(() => false) }));
vi.mock("@tauri-apps/plugin-dialog", () => ({ save: vi.fn() }));

const storageKey = "hydroagent.reasoning-templates.v1";

function templateFile(template: unknown) {
  const file = new File([""], "reasoning-template.json", { type: "application/json" });
  Object.defineProperty(file, "text", {
    value: async () => JSON.stringify({ format: "hydroagent.reasoning-template", version: 1, template }),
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
      format: "hydroagent.reasoning-template",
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
        format: "hydroagent.reasoning-template",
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
