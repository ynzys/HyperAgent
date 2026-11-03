import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type AgentDescriptor } from "../api";
import { AgentSettings } from "../AgentSettings";

vi.mock("../product", async (importOriginal) => ({ ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true }));
afterEach(() => vi.restoreAllMocks());

describe("Web Agent installation", () => {
  it("installs Git sources through the existing administrator endpoint and retains ZIP upload", async () => {
    vi.spyOn(api, "agents").mockResolvedValue({ distribution_agents: [], global_agents: [], project_agents: [], effective_agents: [], catalog_hash: "empty" });
    vi.spyOn(api, "applicationSettings").mockResolvedValue({ default_web_url: "https://example.test" });
    vi.spyOn(api, "agent").mockResolvedValue({ content: "Agent" });
    const descriptor = { name: "assistant", scope: "global", status: "ready" } as AgentDescriptor;
    const install = vi.spyOn(api, "installGitAgent").mockResolvedValue(descriptor);
    const upload = vi.spyOn(api, "uploadAgentArchive");
    render(<AgentSettings project={null} />);
    await screen.findByRole("tab", { name: "Git repository" });
    expect(screen.getByPlaceholderText("Click to choose a ZIP file")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Git repository" }));
    fireEvent.change(screen.getByLabelText("Repository URL"), { target: { value: "https://example.test/agents.git" } });
    fireEvent.change(screen.getByPlaceholderText("main"), { target: { value: "main" } });
    fireEvent.submit(screen.getByLabelText("Repository URL").closest("form")!);
    await waitFor(() => expect(install).toHaveBeenCalledWith({ scope: "global", url: "https://example.test/agents.git", ref: "main" }));
    expect(upload).not.toHaveBeenCalled();
  });
});
