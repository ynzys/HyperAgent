import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api, type ToolPackageCatalog } from "../api";
import { ToolSettings } from "../ToolSettings";

describe("ToolSettings built-in tools", () => {
  afterEach(() => vi.restoreAllMocks());

  it("ignores a tool catalog response from the previous project", async () => {
    let resolveFirstProject!: (catalog: ToolPackageCatalog) => void;
    let resolveSecondProject!: (catalog: ToolPackageCatalog) => void;
    const toolPackages = vi.spyOn(api, "toolPackages")
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirstProject = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveSecondProject = resolve; }));
    vi.spyOn(api, "builtinToolCatalog").mockResolvedValue([]);
    const descriptor = (id: string) => ({
      id, version: "1.0.0", description: "test package", scope: "project" as const,
      source: "local", status: "ready" as const, content_hash: id, resource_count: 0,
      enabled: true, trusted: true, tools: [],
    });
    const firstProject = { id: "project-1", canonical_path: "/one", display_name: "One", trust_state: "trusted", archived: false, removed: false };
    const secondProject = { ...firstProject, id: "project-2", canonical_path: "/two", display_name: "Two" };
    const { rerender } = render(<ToolSettings project={firstProject} canManageGlobal={false} />);
    rerender(<ToolSettings project={secondProject} canManageGlobal={false} />);

    await waitFor(() => expect(toolPackages).toHaveBeenCalledTimes(2));
    resolveSecondProject({ global_tools: [], project_tools: [descriptor("second-project-tool")] });
    expect(await screen.findByText("second-project-tool")).toBeInTheDocument();
    resolveFirstProject({ global_tools: [], project_tools: [descriptor("first-project-tool")] });

    await waitFor(() => expect(screen.queryByText("first-project-tool")).not.toBeInTheDocument());
    expect(screen.getByText("second-project-tool")).toBeInTheDocument();
  });

  it("shows built-ins in the same scope tabs and opens read-only tool details", async () => {
    const catalog: ToolPackageCatalog = {
      global_tools: [],
      project_tools: [],
      builtin_capabilities: [{
        id: "builtin:video-generation",
        status: "ready",
        enabled: true,
        tools: [
          {
            name: "generate_video",
            description: "Generate a video from a prompt.",
            requires_approval: true,
            input_schema: { type: "object", properties: { prompt: { type: "string" } } },
            enabled: true,
          },
          {
            name: "list_video_generation_profiles",
            description: "List configured video profiles.",
            requires_approval: false,
            input_schema: { type: "object", properties: {} },
            enabled: false,
          },
        ],
      }],
    };
    vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
    const builtinToolCatalog = vi.spyOn(api, "builtinToolCatalog").mockResolvedValue(catalog.builtin_capabilities || []);

    render(<ToolSettings project={null} />);
    const builtInTab = await screen.findByRole("tab", { name: "Built-in tools" });
    expect(builtinToolCatalog).not.toHaveBeenCalled();
    fireEvent.click(builtInTab);
    expect(builtinToolCatalog).toHaveBeenCalledWith(undefined);
    expect(await screen.findByRole("heading", { name: "generate_video" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "list_video_generation_profiles" }));
    expect(screen.getByRole("heading", { name: "list_video_generation_profiles" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Global" }));
    fireEvent.click(builtInTab);
    expect(await screen.findByRole("heading", { name: "generate_video" })).toBeInTheDocument();
    expect(builtinToolCatalog).toHaveBeenCalledTimes(1);
    const search = await screen.findByRole("searchbox", { name: "Filter by tool name or capability" });
    fireEvent.change(search, { target: { value: "VIDEO-GENERATION" } });
    expect(screen.getByRole("button", { name: /generate_video/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /list_video_generation_profiles/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /web_search/ })).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "unknown-tool" } });
    expect(screen.getByText("No built-in tools match this filter.")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "generate_video" } });

    const toolEntry = await screen.findByRole("button", { name: /generate_video/ });
    fireEvent.click(toolEntry);

    expect(screen.getByRole("heading", { name: "generate_video" })).toBeInTheDocument();
    expect(screen.getByText("Built-in tools · Video generation")).toBeInTheDocument();
    expect(screen.getByText("Generate a video from a prompt.")).toBeInTheDocument();
    expect(screen.getByText(/"prompt"/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Read-only built-in tool" })).toHaveAttribute(
      "title",
      "Built-in tools are provided by HyperAgent and cannot be changed or deleted here. Enablement controls whether they are loaded into future Runs.",
    );
    expect(screen.queryByText(/Built-in tools are provided by HyperAgent/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Trust this tool package's code")).not.toBeInTheDocument();
    expect(screen.getAllByRole("switch", { name: /generate_video/ })).toHaveLength(2);
  });

  it("groups built-ins and persists group and individual tool toggles", async () => {
    const catalog: ToolPackageCatalog = {
      global_tools: [], project_tools: [],
      builtin_capabilities: [{
        id: "builtin:sample", status: "ready", enabled: true,
        tools: [{ name: "sample_tool", description: "A sample tool", requires_approval: false, input_schema: { type: "object" }, enabled: true }],
      }],
    };
    vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
    vi.spyOn(api, "builtinToolCatalog").mockResolvedValue(catalog.builtin_capabilities || []);
    const setGroup = vi.spyOn(api, "setBuiltinCapabilityEnabled")
      .mockResolvedValueOnce({ capability_id: "builtin:sample", enabled: false })
      .mockResolvedValueOnce({ capability_id: "builtin:sample", enabled: true });
    const setTool = vi.spyOn(api, "setBuiltinToolEnabled").mockResolvedValue({ capability_id: "builtin:sample", tool_name: "sample_tool", enabled: false });

    render(<ToolSettings project={null} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Built-in tools" }));
    const groupSwitch = await screen.findByRole("switch", { name: /sample / });
    expect(screen.queryByText("builtin:sample")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /sample/, expanded: true })).toBeInTheDocument();
    const [toolSwitch, detailSwitch] = await screen.findAllByRole("switch", { name: /sample_tool/ });
    fireEvent.click(groupSwitch);
    await vi.waitFor(() => expect(groupSwitch).not.toBeChecked());
    expect(toolSwitch).toBeDisabled();
    expect(detailSwitch).toBeDisabled();
    fireEvent.click(groupSwitch);
    await vi.waitFor(() => expect(groupSwitch).toBeChecked());
    fireEvent.click(toolSwitch);
    expect(setGroup).toHaveBeenCalledWith("builtin:sample", false, undefined);
    expect(setGroup).toHaveBeenCalledWith("builtin:sample", true, undefined);
    await vi.waitFor(() => expect(setTool).toHaveBeenCalledWith("builtin:sample", "sample_tool", false, undefined));
    expect(api.toolPackages).toHaveBeenCalledTimes(1);
  });

  it("registers an ordinary CLI without a tool package manifest", async () => {
    vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
    const registerLocalCli = vi.spyOn(api, "registerLocalCli").mockResolvedValue({
      id: "ffmpeg", version: "0.0.0", description: "Media CLI", scope: "global", source: "cli",
      kind: "cli", status: "ready", content_hash: "hash", resource_count: 1, enabled: true, trusted: true,
      tools: [{ name: "run_cli", description: "Media CLI", input_schema: { type: "object" } }],
    });

    render(<ToolSettings project={null} />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Executable or command" }), { target: { value: "ffmpeg" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Tool ID" }), { target: { value: "ffmpeg" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Purpose (optional)" }), { target: { value: "Media CLI" } });
    fireEvent.click(screen.getByRole("button", { name: "Register CLI" }));

    expect(await screen.findByRole("heading", { name: "ffmpeg" })).toBeInTheDocument();
    expect(registerLocalCli).toHaveBeenCalledWith({ scope: "global", id: "ffmpeg", executable: "ffmpeg", description: "Media CLI" });
  });

  it("asks before replacing an installed package and retries with replace enabled", async () => {
    vi.spyOn(api, "toolPackages").mockResolvedValue({ global_tools: [], project_tools: [] });
    const installed = {
      id: "code-video-pipeline", version: "2.1.0", description: "Video tools", scope: "global" as const,
      source: "local", status: "ready" as const, content_hash: "new-hash", resource_count: 3,
      enabled: true, trusted: true,
      tools: [{ name: "prepare_video", description: "Prepare a video", input_schema: { type: "object" } }],
    };
    const installLocalToolPackage = vi.spyOn(api, "installLocalToolPackage")
      .mockRejectedValueOnce(new Error("Tool package 'code-video-pipeline' already exists in the global directory"))
      .mockResolvedValueOnce(installed);

    render(<ToolSettings project={null} />);
    await screen.findByRole("tab", { name: "Global" });
    fireEvent.click(screen.getByRole("tab", { name: "Local directory" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Tool package directory" }), { target: { value: "C:/agents/code-video-pipeline" } });
    fireEvent.submit(screen.getByRole("textbox", { name: "Tool package directory" }).closest("form")!);

    expect(await screen.findByRole("alertdialog")).toHaveTextContent("This replaces the CLI registration or Tool package with the same ID in the current scope.");
    expect(installLocalToolPackage).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Replace and install" }));

    await screen.findByRole("heading", { name: "code-video-pipeline" });
    expect(installLocalToolPackage).toHaveBeenNthCalledWith(2, {
      scope: "global", source_path: "C:/agents/code-video-pipeline", replace: true,
    });
  });
});
