import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { McpSettings } from "../McpSettings";
import { api, type McpCatalog, type McpDiscovery, type McpServerConfigDocument, type McpServerConfigValues, type McpServerDescriptor } from "../api";

const server: McpServerDescriptor = {
  server_id: "demo-server",
  scope: "global",
  source: "managed",
  status: "ready",
  transport: "stdio",
  command: "npx",
  args: ["-y", "demo-mcp"],
  env_keys: ["ROOT", "TOKEN"],
  header_keys: [],
  enabled: true,
  trusted: true,
  tool_allowlist: [],
  tool_denylist: [],
  config_fingerprint: "demo-fingerprint",
};

const catalog: McpCatalog = { catalog_hash: "mcp-catalog", servers: [server] };
const discovery: McpDiscovery = { server_id: server.server_id, scope: server.scope, status: "missing", discovery: null };
const refreshedDiscovery: McpDiscovery = {
  ...discovery,
  status: "ready",
  persisted: true,
  discovery: { tools: [], prompts: [], resources: [] },
};

const remoteServer: McpServerDescriptor = {
  ...server,
  server_id: "remote-demo",
  transport: "streamable_http",
  command: null,
  args: [],
  url: "https://example.test/mcp/${MCP_TOKEN}",
  env_keys: ["MCP_TOKEN"],
  header_keys: ["Authorization"],
};

function configDocument(env: Record<string, string>): McpServerConfigDocument {
  return {
    server_id: server.server_id,
    scope: server.scope,
    source: "managed",
    config: {
      type: "stdio",
      command: "npx",
      args: ["-y", "demo-mcp"],
      env,
      enabled: true,
      trusted: true,
    },
    masked_env_keys: [],
    masked_header_keys: [],
  };
}

function values(env: Record<string, string>): McpServerConfigValues {
  return {
    server_id: server.server_id,
    scope: server.scope,
    env,
    headers: {},
    masked_env_keys: [],
    masked_header_keys: [],
  };
}

describe("McpSettings environment variables", () => {
  afterEach(() => vi.restoreAllMocks());

  it("opens the add-server panel on JSON import and keeps manual setup available", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue({ catalog_hash: "empty", servers: [] });

    render(<McpSettings project={null} />);
    const importTab = await screen.findByRole("tab", { name: "Import JSON" });
    const tabLabels = Array.from(screen.getByRole("tablist", { name: "MCP server source" }).querySelectorAll("[role='tab']"), (tab) => tab.textContent);
    expect(tabLabels).toEqual(["Import JSON", "Manual configuration"]);
    expect(importTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("MCP JSON")).toBeInTheDocument();
    expect(screen.queryByLabelText("Server ID")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Manual configuration" }));
    expect(screen.getByLabelText("Server ID")).toBeInTheDocument();
  });

  it("selects the newly imported server and opens its installed JSON", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue({ catalog_hash: "empty", servers: [] });
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    vi.spyOn(api, "importMcpDocument").mockResolvedValue(catalog);
    const refreshMcpServer = vi.spyOn(api, "refreshMcpServer").mockResolvedValue(refreshedDiscovery);

    render(<McpSettings project={null} />);
    fireEvent.change(await screen.findByLabelText("MCP JSON"), {
      target: { value: JSON.stringify({ mcpServers: { [server.server_id]: { type: "stdio", command: "npx", args: ["-y", "demo-mcp"] } } }) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save MCP servers" }));

    expect(await screen.findByLabelText("Installed MCP server JSON")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "JSON configuration" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("button", { name: /demo-server/ })).toBeInTheDocument();
    await waitFor(() => expect(refreshMcpServer).toHaveBeenCalledWith("global", server.server_id, undefined));
  });

  it("completes a single-server shorthand into editable JSON before saving", async () => {
    const importedServer = { ...server, server_id: "hypercua-mcp" };
    vi.spyOn(api, "mcpServers").mockResolvedValue({ catalog_hash: "empty", servers: [] });
    const importMcpDocument = vi.spyOn(api, "importMcpDocument").mockResolvedValue({ catalog_hash: "imported", servers: [importedServer] });

    render(<McpSettings project={null} />);
    const editor = await screen.findByLabelText("MCP JSON");
    fireEvent.change(editor, {
      target: { value: JSON.stringify({ command: "npx", args: ["-y", "hypercua-mcp@0.1.0"] }) },
    });
    fireEvent.blur(editor);

    const completedText = (editor as HTMLTextAreaElement).value;
    expect(JSON.parse(completedText)).toEqual({
      mcpServers: {
        "hypercua-mcp": { command: "npx", args: ["-y", "hypercua-mcp@0.1.0"] },
      },
    });

    fireEvent.change(editor, {
      target: { value: JSON.stringify({ mcpServers: { "hypercua-mcp": { command: "npx", args: ["-y", "hypercua-mcp@0.1.0", "--custom"] } } }) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save MCP servers" }));

    await waitFor(() => expect(importMcpDocument).toHaveBeenCalledWith(expect.objectContaining({
      document: { mcpServers: { "hypercua-mcp": { command: "npx", args: ["-y", "hypercua-mcp@0.1.0", "--custom"] } } },
    })));
  });

  it("does not auto-refresh an imported MCP server that is not trusted", async () => {
    const untrustedServer = { ...server, trusted: false };
    vi.spyOn(api, "mcpServers").mockResolvedValue({ catalog_hash: "empty", servers: [] });
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    vi.spyOn(api, "importMcpDocument").mockResolvedValue({ catalog_hash: "untrusted", servers: [untrustedServer] });
    const refreshMcpServer = vi.spyOn(api, "refreshMcpServer").mockResolvedValue(refreshedDiscovery);

    render(<McpSettings project={null} />);
    fireEvent.change(await screen.findByLabelText("MCP JSON"), {
      target: { value: JSON.stringify({ mcpServers: { [server.server_id]: { type: "stdio", command: "npx", trusted: false } } }) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save MCP servers" }));

    expect(await screen.findByLabelText("Installed MCP server JSON")).toBeInTheDocument();
    expect(refreshMcpServer).not.toHaveBeenCalled();
  });

  it("accepts a standard mcpServers document in the installed JSON editor", async () => {
    const config = {
      command: "C:\\Python313\\python.exe",
      args: ["-m", "transformer_mcp.server"],
      env: {
        PYTHONPATH: "C:\\workspace\\develop\\SolidworksTransformer-agent\\src",
        TRANSFORMER_AGENT_DB: "C:\\workspace\\develop\\SolidworksTransformer-agent\\artifacts\\checkpoints.sqlite3",
      },
    };
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    const saveMcpServerConfig = vi.spyOn(api, "saveMcpServerConfig").mockResolvedValue(server);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    expect(screen.getByRole("tab", { name: "JSON configuration" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));
    const editor = await screen.findByLabelText("Installed MCP server JSON");
    fireEvent.change(editor, { target: { value: JSON.stringify({ mcpServers: { [server.server_id]: config } }, null, 2) } });
    fireEvent.click(screen.getByRole("button", { name: "Save installed JSON" }));

    await waitFor(() => expect(saveMcpServerConfig).toHaveBeenCalledWith("global", server.server_id, config, undefined));
  });

  it("shows a shareable MCP document without HyperAgent management fields", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({ ROOT: "C:/workspace" }));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({ ROOT: "C:/workspace" }));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));
    fireEvent.click(await screen.findByRole("tab", { name: "EXPORTABLE JSON" }));

    const exportEditor = await screen.findByLabelText("Exportable MCP JSON configuration") as HTMLTextAreaElement;
    const exported = JSON.parse(exportEditor.value);
    expect(exported.mcpServers[server.server_id]).toMatchObject({
      type: "stdio",
      command: "npx",
      args: ["-y", "demo-mcp"],
      env: { ROOT: "C:/workspace" },
    });
    expect(exported.mcpServers[server.server_id]).not.toHaveProperty("enabled");
    expect(exported.mcpServers[server.server_id]).not.toHaveProperty("trusted");
    expect(screen.getByRole("button", { name: "Download JSON" })).toBeEnabled();
  });

  it("explains when a pasted mcpServers document does not contain the selected server", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    const saveMcpServerConfig = vi.spyOn(api, "saveMcpServerConfig").mockResolvedValue(server);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));
    const editor = await screen.findByLabelText("Installed MCP server JSON");
    fireEvent.change(editor, { target: { value: JSON.stringify({ mcpServers: { another_server: { command: "python" } } }, null, 2) } });
    fireEvent.click(screen.getByRole("button", { name: "Save installed JSON" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("demo-server");
    expect(saveMcpServerConfig).not.toHaveBeenCalled();
  });

  it("edits repeatable environment values and refreshes both editors after each save", async () => {
    const initialEnvironment = { ROOT: "C:/workspace", TOKEN: "${MCP_TOKEN}" };
    const formEnvironment = { ROOT: "C:/workspace", DIRECT: "plain-value", REFERENCE: "${MCP_OTHER}" };
    const jsonEnvironment = { JSON_DIRECT: "literal", JSON_REFERENCE: "${MCP_JSON_TOKEN}" };
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings")
      .mockResolvedValueOnce(values(initialEnvironment))
      .mockResolvedValueOnce(values(formEnvironment))
      .mockResolvedValueOnce(values(jsonEnvironment));
    vi.spyOn(api, "mcpServerConfig")
      .mockResolvedValueOnce(configDocument(initialEnvironment))
      .mockResolvedValueOnce(configDocument(formEnvironment))
      .mockResolvedValueOnce(configDocument(jsonEnvironment));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    const saveMcpServer = vi.spyOn(api, "saveMcpServer").mockResolvedValue(server);
    const saveMcpServerConfig = vi.spyOn(api, "saveMcpServerConfig").mockResolvedValue(server);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    await screen.findByDisplayValue("C:/workspace");

    fireEvent.click(screen.getByRole("button", { name: "Add environment variable" }));
    let names = screen.getAllByLabelText("Name");
    let valuesInputs = screen.getAllByLabelText("Value");
    fireEvent.change(names[2], { target: { value: "DIRECT" } });
    fireEvent.change(valuesInputs[2], { target: { value: "plain-value" } });

    fireEvent.click(screen.getByRole("button", { name: "Add environment variable" }));
    names = screen.getAllByLabelText("Name");
    valuesInputs = screen.getAllByLabelText("Value");
    fireEvent.change(names[3], { target: { value: "REFERENCE" } });
    fireEvent.change(valuesInputs[3], { target: { value: "${MCP_OTHER}" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Remove environment variable" })[1]);

    fireEvent.click(screen.getByRole("button", { name: "Save MCP server" }));
    await waitFor(() => expect(saveMcpServer).toHaveBeenCalledWith(expect.objectContaining({ env: formEnvironment })));

    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));
    const editor = await screen.findByLabelText("Installed MCP server JSON");
    expect((editor as HTMLTextAreaElement).value).toContain('"DIRECT": "plain-value"');
    expect((editor as HTMLTextAreaElement).value).toContain('"REFERENCE": "${MCP_OTHER}"');

    fireEvent.change(editor, { target: { value: JSON.stringify(configDocument(jsonEnvironment).config, null, 2) } });
    fireEvent.click(screen.getByRole("button", { name: "Save installed JSON" }));
    await waitFor(() => expect(saveMcpServerConfig).toHaveBeenCalledWith("global", "demo-server", expect.objectContaining({ env: jsonEnvironment }), undefined));

    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    await waitFor(() => expect(screen.getAllByLabelText("Name")[0]).toHaveValue("JSON_DIRECT"));
    expect(screen.getAllByLabelText("Value")[1]).toHaveValue("${MCP_JSON_TOKEN}");
  });

  it("uses MCP-local variables for remote connection configuration", async () => {
    const remoteCatalog: McpCatalog = { catalog_hash: "remote-catalog", servers: [remoteServer] };
    const remoteDiscovery: McpDiscovery = { server_id: remoteServer.server_id, scope: remoteServer.scope, status: "missing", discovery: null };
    const initialEnvironment = { MCP_TOKEN: "local-token" };
    const savedEnvironment = { MCP_TOKEN: "local-token", REQUEST_ID: "local-request" };
    const remoteConfig = (env: Record<string, string>): McpServerConfigDocument => ({
      server_id: remoteServer.server_id,
      scope: remoteServer.scope,
      source: "managed",
      config: {
        type: "streamable_http",
        url: "https://example.test/mcp/${MCP_TOKEN}",
        env,
        headers: { Authorization: "Bearer ${MCP_TOKEN}" },
        enabled: true,
        trusted: true,
      },
      masked_env_keys: [],
      masked_header_keys: [],
    });
    const remoteValues = (env: Record<string, string>): McpServerConfigValues => ({
      server_id: remoteServer.server_id,
      scope: remoteServer.scope,
      env,
      headers: { Authorization: "Bearer ${MCP_TOKEN}" },
      masked_env_keys: [],
      masked_header_keys: [],
    });
    vi.spyOn(api, "mcpServers").mockResolvedValue(remoteCatalog);
    vi.spyOn(api, "mcpServerSettings")
      .mockResolvedValueOnce(remoteValues(initialEnvironment))
      .mockResolvedValueOnce(remoteValues(savedEnvironment));
    vi.spyOn(api, "mcpServerConfig")
      .mockResolvedValueOnce(remoteConfig(initialEnvironment))
      .mockResolvedValueOnce(remoteConfig(savedEnvironment));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(remoteDiscovery);
    const saveMcpServer = vi.spyOn(api, "saveMcpServer").mockResolvedValue(remoteServer);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /remote-demo/ }));
    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    await screen.findByDisplayValue("local-token");

    fireEvent.click(screen.getByRole("button", { name: "Add environment variable" }));
    const names = screen.getAllByLabelText("Name");
    const valueInputs = screen.getAllByLabelText("Value");
    fireEvent.change(names[1], { target: { value: "REQUEST_ID" } });
    fireEvent.change(valueInputs[1], { target: { value: "local-request" } });
    fireEvent.click(screen.getByRole("button", { name: "Save MCP server" }));

    await waitFor(() => expect(saveMcpServer).toHaveBeenCalledWith(expect.objectContaining({
      transport: "streamable_http",
      env: savedEnvironment,
      headers: { Authorization: "Bearer ${MCP_TOKEN}" },
      replace_env: true,
    })));

    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));
    await waitFor(() => expect((screen.getByLabelText("Installed MCP server JSON") as HTMLTextAreaElement).value).toContain('"REQUEST_ID": "local-request"'));
  });

  it("discards an editor draft when switching configuration modes", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({ ROOT: "C:/workspace" }));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({ ROOT: "C:/workspace" }));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));
    await screen.findByDisplayValue("npx");

    fireEvent.change(screen.getByLabelText("Command"), { target: { value: "draft-command" } });
    fireEvent.click(screen.getByRole("tab", { name: "JSON configuration" }));

    expect(screen.queryByText("Save or discard the current form or JSON changes first")).not.toBeInTheDocument();
    expect((await screen.findByLabelText("Installed MCP server JSON") as HTMLTextAreaElement).value).toContain('"command": "npx"');

    const editor = screen.getByLabelText("Installed MCP server JSON");
    fireEvent.change(editor, { target: { value: '{"type":"stdio","command":"json-draft"}' } });
    fireEvent.click(screen.getByRole("tab", { name: "Basic configuration" }));

    expect(screen.queryByText("Save or discard the current form or JSON changes first")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Command")).toHaveValue("npx");
  });

  it("shows stdio connection ownership and can close all current connections", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue(catalog);
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    vi.spyOn(api, "mcpServerConnections").mockResolvedValue([{
      connection_id: "123",
      scope: "global",
      server_id: server.server_id,
      project_name: "Engineering",
      reuse_scope: "conversation",
      conversation_id: "conversation-1",
      conversation_title: "Debug MCP startup",
      state: "idle",
      active_runs: 0,
      active_calls: 0,
      healthy: true,
    }]);
    const closeAll = vi.spyOn(api, "closeAllMcpServerConnections").mockResolvedValue({ closed: 1, connections: [] });

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("button", { name: /demo-server/ }));
    expect(await screen.findByText(/Debug MCP startup · Engineering/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close all" }));

    await waitFor(() => expect(closeAll).toHaveBeenCalledWith("global", server.server_id, undefined));
  });

  it("saves the selected stdio process reuse scope", async () => {
    vi.spyOn(api, "mcpServers").mockResolvedValue({ catalog_hash: "empty", servers: [] });
    vi.spyOn(api, "mcpServerSettings").mockResolvedValue(values({}));
    vi.spyOn(api, "mcpServerConfig").mockResolvedValue(configDocument({}));
    vi.spyOn(api, "mcpServerDiscovery").mockResolvedValue(discovery);
    const refreshMcpServer = vi.spyOn(api, "refreshMcpServer").mockResolvedValue(refreshedDiscovery);
    const saveMcpServer = vi.spyOn(api, "saveMcpServer").mockResolvedValue({ ...server, reuse_scope: "project" });

    render(<McpSettings project={null} />);
    fireEvent.click(await screen.findByRole("tab", { name: "Manual configuration" }));
    fireEvent.change(await screen.findByLabelText("Server ID"), { target: { value: "shared-server" } });
    fireEvent.change(screen.getByLabelText(/stdio process reuse scope/), { target: { value: "project" } });
    fireEvent.click(screen.getByRole("button", { name: "Save MCP server" }));

    await waitFor(() => expect(saveMcpServer).toHaveBeenCalledWith(expect.objectContaining({ reuse_scope: "project" })));
    await waitFor(() => expect(refreshMcpServer).toHaveBeenCalledWith("global", server.server_id, undefined));
  });
});
