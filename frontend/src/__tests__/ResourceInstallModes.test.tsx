import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentSettings } from "../AgentSettings";
import { api, type AgentDescriptor, type SkillDescriptor } from "../api";
import { SkillSettings } from "../SkillSettings";

vi.mock("../product", async (importOriginal) => ({
  ...await importOriginal<typeof import("../product")>(),
  IS_WEB_MODE: false,
}));

afterEach(() => vi.restoreAllMocks());

const project = {
  id: "project-1",
  canonical_path: "C:/workspace/project",
  display_name: "Hydro Project",
  trust_state: "trusted",
  archived: false,
  removed: false,
};

describe("Desktop Skill and Agent installation sources", () => {
  it("offers both local directory and ZIP import for Skills", async () => {
    const skill = { name: "field-notes", scope: "project", status: "ready" } as SkillDescriptor;
    vi.spyOn(api, "skills").mockResolvedValue({ global_skills: [], project_skills: [], effective_skills: [], catalog_hash: "empty" });
    vi.spyOn(api, "skill").mockResolvedValue({ content: "Skill" });
    const upload = vi.spyOn(api, "uploadSkillArchive").mockResolvedValue(skill);
    render(<SkillSettings project={project} />);

    await screen.findByRole("tab", { name: "Local directory" });
    expect(screen.getByRole("tab", { name: "Upload ZIP archive" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Upload ZIP archive" }));
    const fileInput = document.querySelector<HTMLInputElement>('input[type="file"][accept=".zip,application/zip"]');
    expect(fileInput).not.toBeNull();
    fireEvent.change(fileInput!, { target: { files: [new File(["skill"], "field-notes.zip", { type: "application/zip" })] } });
    fireEvent.submit(fileInput!.closest("form")!);

    await waitFor(() => expect(upload).toHaveBeenCalledWith({
      scope: "global",
      file: expect.objectContaining({ name: "field-notes.zip" }),
    }));
  });

  it("offers both local directory and ZIP import for Agents", async () => {
    const agent = { name: "field-reviewer", scope: "global", status: "ready" } as AgentDescriptor;
    vi.spyOn(api, "agents").mockResolvedValue({ distribution_agents: [], global_agents: [], project_agents: [], effective_agents: [], catalog_hash: "empty" });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.test", enable_general_purpose_subagent: false });
    vi.spyOn(api, "agent").mockResolvedValue({ content: "Agent" });
    const upload = vi.spyOn(api, "uploadAgentArchive").mockResolvedValue(agent);
    render(<AgentSettings project={project} />);

    await screen.findByRole("tab", { name: "Local directory" });
    expect(screen.getByRole("tab", { name: "Upload ZIP archive" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Upload ZIP archive" }));
    const fileInput = document.querySelector<HTMLInputElement>('input[type="file"][accept=".zip,application/zip"]');
    expect(fileInput).not.toBeNull();
    fireEvent.change(fileInput!, { target: { files: [new File(["agent"], "field-reviewer.zip", { type: "application/zip" })] } });
    fireEvent.submit(fileInput!.closest("form")!);

    await waitFor(() => expect(upload).toHaveBeenCalledWith({
      scope: "global",
      file: expect.objectContaining({ name: "field-reviewer.zip" }),
    }));
  });
});
