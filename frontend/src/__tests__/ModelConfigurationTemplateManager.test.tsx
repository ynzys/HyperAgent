import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ModelConfigurationTemplateRecord } from "../api";
import { ModelConfigurationTemplateManager } from "../ModelConfigurationTemplateManager";

const geminiTemplate: ModelConfigurationTemplateRecord = {
  id: "gemini-official",
  name: "Google Gemini 官方",
  name_en: "Google Gemini official",
  provider: "google_genai",
  base_url: "https://generativelanguage.googleapis.com",
  api_key_signup_url: "https://aistudio.google.com/apikey",
  request_protocol: "provider_native",
  default_model: "gemini-4-neon",
  models: ["gemini-4-neon", "gemini-4-hydrogen"],
  vision_models: ["gemini-4-neon", "gemini-4-hydrogen"],
  reasoning_template_id: "builtin-gemini",
  is_builtin: true,
  builtin_modified: false,
};

const glmResponsesTemplate: ModelConfigurationTemplateRecord = {
  id: "glm-responses",
  name: "智谱 GLM Responses",
  name_en: "Zhipu GLM Responses",
  provider: "openai_compatible",
  base_url: "https://open.bigmodel.cn/api/v1",
  api_key_signup_url: "https://open.bigmodel.cn/usercenter/proj-mgmt/apikeys",
  request_protocol: "responses",
  request_protocol_locked: true,
  default_model: "glm-5.4",
  models: ["glm-5.3", "glm-5.4"],
  vision_models: [],
  reasoning_template_id: "builtin-glm5-responses",
  is_builtin: true,
  builtin_modified: false,
};

describe("ModelConfigurationTemplateManager", () => {
  it("persists edits to a built-in model template", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ModelConfigurationTemplateManager templates={[geminiTemplate]} reasoningTemplates={[]} onSave={onSave} onClose={vi.fn()} />);

    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://gateway.example.test/gemini" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(onSave).toHaveBeenCalledOnce());
    expect(onSave.mock.calls[0][0]).toEqual([expect.objectContaining({
      id: "gemini-official",
      base_url: "https://gateway.example.test/gemini",
      default_model: "gemini-4-neon",
      models: ["gemini-4-neon", "gemini-4-hydrogen"],
    })]);
  });

  it("does not allow deleting a built-in template", () => {
    render(<ModelConfigurationTemplateManager templates={[geminiTemplate]} reasoningTemplates={[]} onSave={vi.fn()} onClose={vi.fn()} />);

    expect(screen.queryByRole("button", { name: "Delete template" })).not.toBeInTheDocument();
  });

  it("keeps a built-in GLM endpoint on its configured request protocol", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ModelConfigurationTemplateManager templates={[glmResponsesTemplate]} reasoningTemplates={[]} onSave={onSave} onClose={vi.fn()} />);

    expect(screen.getByLabelText("Request protocol")).toBeDisabled();
    expect(screen.getByLabelText("Request protocol")).toHaveValue("responses");

    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(onSave).toHaveBeenCalledWith([expect.objectContaining({
      id: "glm-responses",
      request_protocol: "responses",
      request_protocol_locked: true,
    })]));
  });

  it("creates a custom template and persists it alongside the built-ins", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ModelConfigurationTemplateManager templates={[geminiTemplate]} reasoningTemplates={[]} onSave={onSave} onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "New template" }));
    fireEvent.change(screen.getByLabelText("Template name"), { target: { value: "My gateway" } });
    fireEvent.change(screen.getByLabelText("English name"), { target: { value: "My gateway" } });
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://gateway.example.test/v1" } });
    fireEvent.change(screen.getByLabelText("Model ID"), { target: { value: "gpt-new" } });
    fireEvent.click(screen.getByRole("button", { name: "Add model manually" }));
    fireEvent.change(screen.getByLabelText("Default model"), { target: { value: "gpt-new" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(onSave).toHaveBeenCalledOnce());
    expect(onSave.mock.calls[0][0]).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: "gemini-official", is_builtin: true }),
      expect.objectContaining({
        id: expect.stringMatching(/^custom-/),
        name: "My gateway",
        base_url: "https://gateway.example.test/v1",
        default_model: "gpt-new",
        models: ["gpt-new"],
        is_builtin: false,
      }),
    ]));
  });

  it("copies a template into an independent editable custom template", async () => {
    const onSave = vi.fn().mockResolvedValue(undefined);
    render(<ModelConfigurationTemplateManager templates={[geminiTemplate]} reasoningTemplates={[]} onSave={onSave} onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Copy template" }));
    expect(screen.getByLabelText("Template name")).toHaveValue("Google Gemini 官方 (copy)");
    expect(screen.getByLabelText("English name")).toHaveValue("Google Gemini official (copy)");
    fireEvent.change(screen.getByLabelText("API URL"), { target: { value: "https://gateway.example.test/gemini" } });
    fireEvent.click(screen.getByRole("button", { name: "Save configuration" }));

    await waitFor(() => expect(onSave).toHaveBeenCalledOnce());
    expect(onSave.mock.calls[0][0]).toEqual(expect.arrayContaining([
      expect.objectContaining({
        id: "gemini-official",
        name: "Google Gemini 官方",
        base_url: "https://generativelanguage.googleapis.com",
        is_builtin: true,
      }),
      expect.objectContaining({
        id: expect.stringMatching(/^custom-/),
        name: "Google Gemini 官方 (copy)",
        name_en: "Google Gemini official (copy)",
        base_url: "https://gateway.example.test/gemini",
        api_key_signup_url: geminiTemplate.api_key_signup_url,
        request_protocol: geminiTemplate.request_protocol,
        default_model: geminiTemplate.default_model,
        models: geminiTemplate.models,
        vision_models: geminiTemplate.vision_models,
        reasoning_template_id: geminiTemplate.reasoning_template_id,
        is_builtin: false,
        builtin_modified: false,
      }),
    ]));
  });

  it("gives repeated copies distinct names", () => {
    render(<ModelConfigurationTemplateManager templates={[geminiTemplate]} reasoningTemplates={[]} onSave={vi.fn()} onClose={vi.fn()} />);

    const copyButtons = screen.getAllByRole("button", { name: "Copy template" });
    fireEvent.click(copyButtons[0]);
    fireEvent.click(copyButtons[0]);

    expect(screen.getByLabelText("Template name")).toHaveValue("Google Gemini 官方 (copy) 2");
    expect(screen.getByLabelText("English name")).toHaveValue("Google Gemini official (copy) 2");
  });
});
