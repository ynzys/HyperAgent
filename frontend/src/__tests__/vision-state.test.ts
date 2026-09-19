import { describe, expect, it } from "vitest";
import { canRecognizeImages, selectedVisionMcpCount } from "../vision-state";
import type { McpServerDescriptor } from "../api";

function server(overrides: Partial<McpServerDescriptor> = {}): McpServerDescriptor {
  return {
    server_id: "mcp-vision-server",
    scope: "global",
    source: "managed",
    status: "ready",
    transport: "stdio",
    command: "npx",
    args: [],
    env_keys: [],
    header_keys: [],
    enabled: true,
    trusted: true,
    vision: true,
    tool_allowlist: [],
    tool_denylist: [],
    config_fingerprint: "fingerprint",
    ...overrides,
  };
}

describe("canRecognizeImages", () => {
  it("recognizes images whenever the model itself takes them", () => {
    expect(canRecognizeImages("supported", 0)).toBe(true);
    expect(canRecognizeImages("supported", 2)).toBe(true);
  });

  it("needs a vision MCP server for every other state, including unknown", () => {
    expect(canRecognizeImages("unsupported", 0)).toBe(false);
    expect(canRecognizeImages("unknown", 0)).toBe(false);
    expect(canRecognizeImages("unsupported", 1)).toBe(true);
    expect(canRecognizeImages("unknown", 1)).toBe(true);
  });
});

describe("selectedVisionMcpCount", () => {
  it("counts only a selected server the user declared as the image one", () => {
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server()])).toBe(1);
    expect(selectedVisionMcpCount(["mcp:global:other"], [server()])).toBe(0);
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server({ vision: false })])).toBe(0);
    // The scope is part of the reference, so a project server is not the global one.
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server({ scope: "project" })])).toBe(0);
  });

  it("ignores a server a Run would not load", () => {
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server({ enabled: false })])).toBe(0);
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server({ trusted: false })])).toBe(0);
    expect(selectedVisionMcpCount(["mcp:global:mcp-vision-server"], [server({ status: "invalid" })])).toBe(0);
  });
});
