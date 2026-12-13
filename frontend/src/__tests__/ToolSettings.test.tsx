import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { api, type ToolPackageCatalog } from "../api";
import { ToolSettings } from "../ToolSettings";

describe("ToolSettings built-in tools", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows built-ins in the same scope tabs and opens read-only tool details", async () => {
    const catalog: ToolPackageCatalog = {
      global_tools: [],
      project_tools: [],
      builtin_capabilities: [{
        id: "builtin:video-generation",
        status: "ready",
        tools: [
          {
            name: "generate_video",
            description: "Generate a video from a prompt.",
            requires_approval: true,
            input_schema: { type: "object", properties: { prompt: { type: "string" } } },
          },
          {
            name: "list_video_generation_profiles",
            description: "List configured video profiles.",
            requires_approval: false,
            input_schema: { type: "object", properties: {} },
          },
        ],
      }],
    };
    vi.spyOn(api, "toolPackages").mockResolvedValue(catalog);

    render(<ToolSettings project={null} />);

    fireEvent.click(await screen.findByRole("tab", { name: "Built-in tools" }));
    const search = await screen.findByRole("searchbox", { name: "Filter by tool name or capability" });
    fireEvent.change(search, { target: { value: "VIDEO-GENERATION" } });
    expect(screen.getByRole("button", { name: /generate_video/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /list_video_generation_profiles/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /web_search/ })).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "unknown-tool" } });
    expect(screen.getByText("No built-in tools match this filter.")).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "generate_video" } });

    const toolEntry = await screen.findByRole("button", { name: /generate_video/ });
    expect(screen.getByText("builtin:video-generation")).toBeInTheDocument();
    fireEvent.click(toolEntry);

    expect(screen.getByRole("heading", { name: "generate_video" })).toBeInTheDocument();
    expect(screen.getByText("Generate a video from a prompt.")).toBeInTheDocument();
    expect(screen.getByText(/"prompt"/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Read-only built-in tool" })).toHaveAttribute(
      "title",
      "Built-in tools are provided by HyperAgent and cannot be changed or deleted here. Availability depends on Agent capability declarations and the active Run policy.",
    );
    expect(screen.queryByText(/Built-in tools are provided by HyperAgent/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Trust this tool package's code")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Allow Agents to call it in Runs")).not.toBeInTheDocument();
  });
});
