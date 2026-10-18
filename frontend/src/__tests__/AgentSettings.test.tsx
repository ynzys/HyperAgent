import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentSettings } from "../AgentSettings";
import { api, type AgentCatalog } from "../api";

const catalog: AgentCatalog = {
  distribution_agents: [],
  global_agents: [],
  project_agents: [],
  effective_agents: [],
  catalog_hash: 'agents',
};

describe("AgentSettings general-purpose toggle", () => {
  afterEach(() => vi.restoreAllMocks());

  it("defaults off and persists the Deep Agents worker setting", async () => {
    vi.spyOn(api, "agents").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.baidu.com",
      enable_general_purpose_subagent: false,
    });
    const saveApplicationSettings = vi.spyOn(api, "saveApplicationSettings").mockResolvedValue({
      default_web_url: "https://www.baidu.com",
      enable_general_purpose_subagent: true,
    });

    render(<AgentSettings project={null} />);

    const toggle = await screen.findByRole("switch", { name: "Enable the default general-purpose subagent" });
    expect(toggle).toHaveAttribute("aria-checked", "false");

    fireEvent.click(toggle);
    await waitFor(() => expect(saveApplicationSettings).toHaveBeenCalledWith({ enable_general_purpose_subagent: true }));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
  });

  it("shows the current project name in the project scope", async () => {
    vi.spyOn(api, "agents").mockResolvedValue(catalog);
    vi.spyOn(api, "applicationSettings").mockResolvedValue({
      default_web_url: "https://www.baidu.com",
      enable_general_purpose_subagent: false,
    });

    render(<AgentSettings project={{ id: "project-1", canonical_path: "C:/workspace/project", display_name: "Hydro Project", trust_state: "trusted", archived: false, removed: false }} />);

    const projectTab = await screen.findByRole("tab", { name: "Project: Hydro Project" });
    fireEvent.click(projectTab);

    expect(await screen.findByRole("heading", { name: "Install to Project: Hydro Project" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Project: Hydro Project" })).toBeInTheDocument();
  });
});
