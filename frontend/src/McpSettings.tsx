import { FormEvent, useEffect, useMemo, useState } from "react";
import { Eye, EyeOff, FileInput, FolderOpen, Grid2X2Plus, Plus, RefreshCw, Save, Trash2, Wifi } from "lucide-react";
import { api, McpCatalog, McpDiscovery, McpScope, McpServerConfigDocument, McpServerConfigValues, McpServerDescriptor, McpServerInput, McpTransport, Project } from "./api";
import "./McpSettings.css";

type Selection = { scope: McpScope; serverId: string } | null;
type AddMode = "manual" | "import";
type StdioLaunchMode = "npx" | "npm_global" | "custom";

function scopeTitle(scope: McpScope, project: Project | null) {
  return scope === "global" ? "Global MCP servers" : `Project MCP servers${project ? `: ${project.display_name}` : ""}`;
}

function addTarget(scope: McpScope, project: Project | null) {
  return scope === "global" ? "Global" : `Project: ${project?.display_name || "current project"}`;
}

function discoveryDateLabel(value?: string | null) {
  if (!value) return "Not persisted";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : `Discovered ${date.toLocaleString()}`;
}

function splitLines(value: string) {
  return value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}

function parseMapping(value: string) {
  const result: Record<string, string> = {};
  for (const line of splitLines(value)) {
    const separator = line.indexOf("=");
    if (separator <= 0) throw new Error(`Use KEY=value format: ${line}`);
    result[line.slice(0, separator).trim()] = line.slice(separator + 1).trim();
  }
  return result;
}

function formatMapping(values: Record<string, string>) {
  return Object.entries(values).map(([key, value]) => `${key}=${value}`).join("\n");
}

function formatJsonConfig(config: Record<string, unknown>) {
  return JSON.stringify(config, null, 2);
}

const MCP_IMPORT_TEMPLATES = [
  {
    id: "stdio",
    label: "stdio",
    description: "Local command",
    document: {
      mcpServers: {
        "local-server": {
          type: "stdio",
          command: "npx",
          args: ["-y", "@modelcontextprotocol/server-filesystem", "C:/workspace"],
          env: {},
        },
      },
    },
  },
  {
    id: "sse",
    label: "SSE",
    description: "Remote SSE endpoint",
    document: {
      mcpServers: {
        "remote-sse": {
          type: "sse",
          url: "https://example.com/sse",
          headers: { Authorization: "Bearer <token>" },
        },
      },
    },
  },
  {
    id: "streamable-http",
    label: "Streamable HTTP",
    description: "Remote MCP endpoint",
    document: {
      mcpServers: {
        "remote-mcp": {
          type: "streamable_http",
          url: "https://example.com/mcp",
          headers: { Authorization: "Bearer <token>" },
        },
      },
    },
  },
] as const;

export function McpSettings({ project }: { project: Project | null }) {
  const [scope, setScope] = useState<McpScope>("global");
  const [catalog, setCatalog] = useState<McpCatalog | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [addMode, setAddMode] = useState<AddMode>("manual");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [serverId, setServerId] = useState("");
  const [transport, setTransport] = useState<McpTransport>("stdio");
  const [launchMode, setLaunchMode] = useState<StdioLaunchMode>("npx");
  const [npmPackage, setNpmPackage] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [url, setUrl] = useState("");
  const [env, setEnv] = useState("");
  const [headers, setHeaders] = useState("");
  const [revealSensitive, setRevealSensitive] = useState(false);
  const [loadingValues, setLoadingValues] = useState(false);
  const [valuesDirty, setValuesDirty] = useState(false);
  const [configText, setConfigText] = useState("");
  const [configRevealSensitive, setConfigRevealSensitive] = useState(false);
  const [configDirty, setConfigDirty] = useState(false);
  const [loadingConfig, setLoadingConfig] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [trusted, setTrusted] = useState(false);
  const [allowlist, setAllowlist] = useState("");
  const [denylist, setDenylist] = useState("");
  const [importPath, setImportPath] = useState("");
  const [importText, setImportText] = useState("");
  const [discovery, setDiscovery] = useState<McpDiscovery | null>(null);

  const projectId = project?.id;
  const servers = useMemo(() => (catalog?.servers || []).filter((item) => item.scope === scope), [catalog, scope]);
  const selected = selection ? (catalog?.servers || []).find((item) => item.scope === selection.scope && item.server_id === selection.serverId) || null : null;

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setCatalog(await api.mcpServers(projectId));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoading(false);
    }
  }

  function resetForm(next?: McpServerDescriptor | null) {
    setServerId(next?.server_id || "");
    setTransport(next?.transport || "stdio");
    setCommand(next?.command || "npx");
    setArgs(next?.args.join("\n") || "");
    setLaunchMode(next ? (next.launch_mode === "npm_global" ? "npm_global" : next.command === "npx" ? "npx" : "custom") : "npx");
    setNpmPackage(next?.npm_package || "");
    setUrl(next?.url || "");
    setEnv("");
    setHeaders("");
    setRevealSensitive(false);
    setValuesDirty(false);
    setConfigText("");
    setConfigRevealSensitive(false);
    setConfigDirty(false);
    setEnabled(next?.enabled ?? true);
    setTrusted(next?.trusted ?? true);
    setAllowlist(next?.tool_allowlist.join("\n") || "");
    setDenylist(next?.tool_denylist.join("\n") || "");
    setImportPath("");
    setImportText("");
    setDiscovery(null);
  }

  function beginAdd(mode: AddMode = "manual") {
    setSelection(null);
    resetForm();
    setAddMode(mode);
    setError(null);
  }

  useEffect(() => {
    setCatalog(null);
    beginAdd();
    void load();
  }, [projectId]);

  function chooseScope(nextScope: McpScope) {
    if (nextScope === "project" && !projectId) return;
    setScope(nextScope);
    beginAdd();
  }

  function selectServer(next: McpServerDescriptor) {
    setSelection({ scope: next.scope, serverId: next.server_id });
    resetForm(next);
    setError(null);
    void Promise.all([loadServerValues(next, false), loadServerConfig(next, false), loadServerDiscovery(next)]);
  }

  function applyServerValues(values: McpServerConfigValues, reveal: boolean) {
    setEnv(formatMapping(values.env));
    setHeaders(formatMapping(values.headers));
    setRevealSensitive(reveal);
    setValuesDirty(false);
  }

  async function loadServerValues(next: McpServerDescriptor, reveal: boolean) {
    setLoadingValues(true);
    try {
      const values = await api.mcpServerSettings(next.scope, next.server_id, next.scope === "project" ? projectId : undefined, reveal);
      applyServerValues(values, reveal);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoadingValues(false);
    }
  }

  function applyServerConfig(document: McpServerConfigDocument, reveal: boolean) {
    setConfigText(formatJsonConfig(document.config));
    setConfigRevealSensitive(reveal);
    setConfigDirty(false);
  }

  async function loadServerConfig(next: McpServerDescriptor, reveal: boolean) {
    setLoadingConfig(true);
    try {
      const document = await api.mcpServerConfig(next.scope, next.server_id, next.scope === "project" ? projectId : undefined, reveal);
      applyServerConfig(document, reveal);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoadingConfig(false);
    }
  }

  async function loadServerDiscovery(next: McpServerDescriptor) {
    try {
      const result = await api.mcpServerDiscovery(next.scope, next.server_id, next.scope === "project" ? projectId : undefined);
      setDiscovery(result.status === "missing" ? null : result);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function toggleSensitiveValues() {
    if (!selected || valuesDirty) return;
    setError(null);
    await loadServerValues(selected, !revealSensitive);
  }

  async function toggleConfigSensitiveValues() {
    if (!selected || configDirty || valuesDirty) return;
    setError(null);
    await loadServerConfig(selected, !configRevealSensitive);
  }

  async function saveConfigDocument() {
    if (!selected || !configDirty || valuesDirty) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(configText);
    } catch {
      setError("Installed JSON must be valid JSON.");
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setError("Installed JSON must be a JSON object for this server.");
      return;
    }
    setSavingConfig(true);
    setError(null);
    try {
      const saved = await api.saveMcpServerConfig(selected.scope, selected.server_id, parsed as Record<string, unknown>, selected.scope === "project" ? projectId : undefined);
      await load();
      setSelection({ scope: saved.scope, serverId: saved.server_id });
      resetForm(saved);
      await Promise.all([loadServerValues(saved, false), loadServerConfig(saved, false), loadServerDiscovery(saved)]);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSavingConfig(false);
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const input: McpServerInput = {
        scope,
        server_id: serverId.trim(),
        project_id: scope === "project" ? projectId : undefined,
        transport,
        command: transport === "stdio" ? (launchMode === "npm_global" && !selection ? "npm-global-pending" : command.trim()) : undefined,
        args: transport === "stdio" ? splitLines(args) : [],
        url: transport === "stdio" ? undefined : url.trim(),
        env: transport === "stdio" ? parseMapping(env) : {},
        headers: transport === "stdio" ? {} : parseMapping(headers),
        enabled,
        trusted,
        tool_allowlist: splitLines(allowlist),
        tool_denylist: splitLines(denylist),
        replace: Boolean(selection),
        replace_env: Boolean(selection && transport === "stdio"),
        replace_headers: Boolean(selection && transport !== "stdio"),
      };
      const saved = transport === "stdio" && launchMode === "npm_global" && !selection
        ? await api.installMcpNpmGlobal({ package_name: npmPackage.trim(), ...(command.trim() ? { command: command.trim() } : {}), server: input })
        : await api.saveMcpServer(input);
      await load();
      setSelection({ scope, serverId: input.server_id });
      resetForm(saved);
      await Promise.all([loadServerValues(saved, false), loadServerConfig(saved, false), loadServerDiscovery(saved)]);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!selected) return;
    setSaving(true);
    setError(null);
    try {
      await api.deleteMcpServer(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined);
      beginAdd();
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function testConnection() {
    if (!selected) return;
    setTesting(true);
    setError(null);
    try {
      const result = await api.testMcpServer(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined);
      setDiscovery({ ...result, persisted: false });
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setTesting(false);
    }
  }

  async function refreshDiscovery() {
    if (!selected) return;
    setTesting(true);
    setError(null);
    try {
      const result = await api.refreshMcpServer(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined);
      setDiscovery({ ...result, persisted: true });
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setTesting(false);
    }
  }

  async function saveImportDocument() {
    let document: unknown;
    try {
      document = JSON.parse(importText);
    } catch {
      setError("MCP JSON must be valid JSON.");
      return;
    }
    if (!document || typeof document !== "object" || Array.isArray(document)) {
      setError("MCP JSON must be an object containing mcpServers.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await api.importMcpDocument({
        scope,
        document: document as Record<string, unknown>,
        project_id: scope === "project" ? projectId : undefined,
      });
      setImportPath("");
      setImportText("");
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function chooseImportFile() {
    setError(null);
    try {
      const selectedPath = await api.chooseMcpFile();
      if (!selectedPath) return;
      setImportPath(selectedPath);
      const result = await api.readMcpImportFile(selectedPath);
      setImportText(result.content);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function loadImportPath() {
    if (!importPath.trim()) return;
    setError(null);
    try {
      const result = await api.readMcpImportFile(importPath.trim());
      setImportText(result.content);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  return <section className="settings-page mcp-settings-page">
    <header className="settings-page-header mcp-settings-header">
      <div><span className="eyebrow">AGENT EXTENSIONS</span><h1>MCP servers</h1><p>Manage trusted external tool providers. Servers are only connected when a Run explicitly loads them.</p></div>
      <button type="button" className="mcp-icon-button" onClick={() => void load()} title="Refresh MCP catalog" aria-label="Refresh MCP catalog" disabled={loading}><RefreshCw size={16} /></button>
    </header>

    <div className="mcp-scope-tabs" role="tablist" aria-label="MCP scope">
      <button type="button" role="tab" aria-selected={scope === "global"} className={scope === "global" ? "selected" : ""} onClick={() => chooseScope("global")}>Global</button>
      <button type="button" role="tab" aria-selected={scope === "project"} className={scope === "project" ? "selected" : ""} onClick={() => chooseScope("project")} disabled={!projectId}>Project{project ? `: ${project.display_name}` : ""}</button>
    </div>

    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="mcp-settings-layout">
      <section className="mcp-catalog" aria-label={scopeTitle(scope, project)}>
        <div className="mcp-catalog-heading">
          <span>{scopeTitle(scope, project)}</span>
          <div><span>{loading ? "Loading" : `${servers.length} configured`}</span><button type="button" className="mcp-catalog-add" onClick={() => beginAdd()} title="Add MCP server" aria-label="Add MCP server"><Plus size={15} /></button></div>
        </div>
        <div className="mcp-list">
          {!loading && servers.length === 0 && <p className="mcp-empty">No MCP servers found in this scope.</p>}
          {servers.map((item) => <button type="button" key={item.server_id} className={`mcp-list-item ${selection?.scope === item.scope && selection.serverId === item.server_id ? "selected" : ""}`} onClick={() => selectServer(item)}>
            <span className="mcp-list-name"><Grid2X2Plus size={15} />{item.server_id}</span>
            <span className="mcp-list-meta"><span>{item.transport || "invalid"}</span><span>{item.source}</span>{item.enabled && <span className="mcp-enabled">enabled</span>}{item.trusted && <span className="mcp-trusted">trusted</span>}</span>
          </button>)}
        </div>
      </section>

      <section className="mcp-detail">
        {selected ? <form onSubmit={save}>
            <div className="mcp-detail-heading">
              <div><span className="eyebrow">EDIT SERVER</span><h2>{selected.server_id}</h2></div>
              <div className="mcp-detail-actions">
                <button type="button" onClick={() => void testConnection()} disabled={testing || selected.status !== "ready"} title="Test connection" aria-label="Test connection"><Wifi size={15} /></button>
                <button type="button" onClick={() => void refreshDiscovery()} disabled={testing || selected.status !== "ready"} title="Refresh capability catalog" aria-label="Refresh capability catalog"><RefreshCw size={15} /></button>
                <button type="button" onClick={() => void remove()} disabled={saving} className="danger" title="Delete MCP server" aria-label="Delete MCP server"><Trash2 size={15} /></button>
              </div>
          </div>
          <McpServerFields
            selected
            serverId={serverId} setServerId={setServerId}
            transport={transport} setTransport={setTransport}
            launchMode={launchMode} setLaunchMode={setLaunchMode}
            npmPackage={npmPackage} setNpmPackage={setNpmPackage}
            command={command} setCommand={setCommand}
            args={args} setArgs={setArgs}
            url={url} setUrl={setUrl}
            env={env} setEnv={(value) => { setEnv(value); setValuesDirty(true); }}
            headers={headers} setHeaders={(value) => { setHeaders(value); setValuesDirty(true); }}
            canRevealSensitive={Boolean(selected)} revealSensitive={revealSensitive} loadingValues={loadingValues} valuesDirty={valuesDirty} onToggleSensitive={() => void toggleSensitiveValues()}
            enabled={enabled} setEnabled={setEnabled}
            trusted={trusted} setTrusted={setTrusted}
            allowlist={allowlist} setAllowlist={setAllowlist}
             denylist={denylist} setDenylist={setDenylist}
           />
           <McpJsonEditor
             value={configText}
             onChange={(value) => { setConfigText(value); setConfigDirty(true); }}
             revealSensitive={configRevealSensitive}
             loading={loadingConfig}
             dirty={configDirty}
             blocked={valuesDirty}
             onToggleSensitive={() => void toggleConfigSensitiveValues()}
             onSave={() => void saveConfigDocument()}
             saving={savingConfig}
           />
           {discovery?.discovery && <section className={`mcp-discovery ${discovery.status === "stale" ? "stale" : ""}`} aria-label="MCP capability catalog">
             <div className="mcp-discovery-heading"><div><span className="eyebrow">CAPABILITY CATALOG</span><strong>{discovery.persisted === false ? "Connection test result" : discovery.status === "stale" ? "Catalog is stale" : "Catalog available"}</strong></div><span>{discoveryDateLabel(discovery.discovered_at)}</span></div>
             <div className="mcp-discovery-grid">
               <div><h3>Tools ({discovery.discovery.tools.length})</h3>{discovery.discovery.tools.length ? <ul>{discovery.discovery.tools.map((tool) => <li key={tool.name}><strong>{tool.name}</strong>{tool.description && <span>{tool.description}</span>}</li>)}</ul> : <p>None discovered.</p>}</div>
               <div><h3>Prompts ({discovery.discovery.prompts.length})</h3>{discovery.discovery.prompts.length ? <ul>{discovery.discovery.prompts.map((prompt) => <li key={prompt.name}><strong>{prompt.name}</strong>{prompt.description && <span>{prompt.description}</span>}</li>)}</ul> : <p>None discovered.</p>}</div>
               <div><h3>Resources ({discovery.discovery.resources.length})</h3>{discovery.discovery.resources.length ? <ul>{discovery.discovery.resources.map((resource) => <li key={resource.uri}><strong>{resource.name || resource.uri}</strong><span>{resource.uri}</span></li>)}</ul> : <p>None discovered.</p>}</div>
             </div>
           </section>}
           {discovery && !discovery.discovery && discovery.status === "stale" && <div className="mcp-discovery stale"><span>Capability catalog is stale. Refresh to discover the current Server capabilities.</span></div>}
           <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving || loadingValues || loadingConfig || configDirty}>{saving ? "Saving..." : "Save MCP server"}</button></footer>
        </form> : <>
          <div className="mcp-detail-heading"><div><span className="eyebrow">ADD MCP SERVER</span><h2>Add an MCP server to {addTarget(scope, project)}</h2></div></div>
          <div className="mcp-source-tabs" role="tablist" aria-label="MCP server source">
            <button type="button" role="tab" aria-selected={addMode === "manual"} className={addMode === "manual" ? "selected" : ""} onClick={() => setAddMode("manual")}>Manual configuration</button>
            <button type="button" role="tab" aria-selected={addMode === "import"} className={addMode === "import" ? "selected" : ""} onClick={() => setAddMode("import")}>Import JSON</button>
          </div>
          {addMode === "manual" ? <form onSubmit={save}>
            <McpServerFields
              selected={false}
              serverId={serverId} setServerId={setServerId}
              transport={transport} setTransport={setTransport}
              launchMode={launchMode} setLaunchMode={setLaunchMode}
              npmPackage={npmPackage} setNpmPackage={setNpmPackage}
              command={command} setCommand={setCommand}
              args={args} setArgs={setArgs}
              url={url} setUrl={setUrl}
              env={env} setEnv={setEnv}
              headers={headers} setHeaders={setHeaders}
              canRevealSensitive={false} revealSensitive={false} loadingValues={false} valuesDirty={false} onToggleSensitive={() => undefined}
              enabled={enabled} setEnabled={setEnabled}
              trusted={trusted} setTrusted={setTrusted}
              allowlist={allowlist} setAllowlist={setAllowlist}
              denylist={denylist} setDenylist={setDenylist}
            />
            <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving}>{saving ? "Saving..." : "Save MCP server"}</button></footer>
          </form> : <form className="mcp-import-form" onSubmit={(event) => { event.preventDefault(); void saveImportDocument(); }}>
            <div className="mcp-import-heading"><span className="eyebrow">MCP JSON</span><p>Paste a standard MCP document, or load one from a local JSON file. Saving targets {addTarget(scope, project)}.</p></div>
            <label>Local JSON file (optional)<span className="mcp-import-file-row"><input className="mcp-import-path" value={importPath} onChange={(event) => setImportPath(event.target.value)} onClick={() => { if (!importPath) void chooseImportFile(); }} placeholder="Click to choose a .json file, or enter a path" /><button type="button" className="mcp-inline-icon" onClick={() => void chooseImportFile()} title="Choose MCP JSON file" aria-label="Choose MCP JSON file"><FolderOpen size={15} /></button><button type="button" className="mcp-inline-icon" onClick={() => void loadImportPath()} disabled={!importPath.trim()} title="Load JSON from path" aria-label="Load JSON from path"><FileInput size={15} /></button></span></label>
            <div className="mcp-import-templates" aria-label="MCP JSON templates"><span>Templates</span><div>{MCP_IMPORT_TEMPLATES.map((template) => <button key={template.id} type="button" onClick={() => setImportText(formatJsonConfig(template.document))} title={template.description}>{template.label}</button>)}</div></div>
            <label>MCP JSON<textarea className="mcp-import-textarea" value={importText} onChange={(event) => setImportText(event.target.value)} spellCheck={false} placeholder={'{\n  "mcpServers": {}\n}'} /></label>
            <small>Missing HyperAgent fields <code>enabled</code> and <code>trusted</code> are saved as <code>true</code>. Explicit <code>false</code> values are preserved.</small>
            <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving || !importText.trim()}><Save size={15} />{saving ? "Saving..." : "Save MCP servers"}</button></footer>
          </form>}
        </>}
      </section>
    </div>
  </section>;
}

type McpServerFieldsProps = {
  selected: boolean;
  serverId: string;
  setServerId: (value: string) => void;
  transport: McpTransport;
  setTransport: (value: McpTransport) => void;
  launchMode: StdioLaunchMode;
  setLaunchMode: (value: StdioLaunchMode) => void;
  npmPackage: string;
  setNpmPackage: (value: string) => void;
  command: string;
  setCommand: (value: string) => void;
  args: string;
  setArgs: (value: string) => void;
  url: string;
  setUrl: (value: string) => void;
  env: string;
  setEnv: (value: string) => void;
  headers: string;
  setHeaders: (value: string) => void;
  canRevealSensitive: boolean;
  revealSensitive: boolean;
  loadingValues: boolean;
  valuesDirty: boolean;
  onToggleSensitive: () => void;
  enabled: boolean;
  setEnabled: (value: boolean) => void;
  trusted: boolean;
  setTrusted: (value: boolean) => void;
  allowlist: string;
  setAllowlist: (value: string) => void;
  denylist: string;
  setDenylist: (value: string) => void;
};

function McpServerFields({
  selected,
  serverId,
  setServerId,
  transport,
  setTransport,
  launchMode,
  setLaunchMode,
  npmPackage,
  setNpmPackage,
  command,
  setCommand,
  args,
  setArgs,
  url,
  setUrl,
  env,
  setEnv,
  headers,
  setHeaders,
  canRevealSensitive,
  revealSensitive,
  loadingValues,
  valuesDirty,
  onToggleSensitive,
  enabled,
  setEnabled,
  trusted,
  setTrusted,
  allowlist,
  setAllowlist,
  denylist,
  setDenylist,
}: McpServerFieldsProps) {
  return <>
    <label>Server ID<input required pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,127}" value={serverId} onChange={(event) => setServerId(event.target.value)} disabled={selected} placeholder="filesystem" /></label>
    <label>Transport<select value={transport} onChange={(event) => setTransport(event.target.value as McpTransport)}><option value="stdio">stdio</option><option value="sse">sse</option><option value="streamable_http">streamable_http</option></select></label>
    {transport === "stdio" ? <>
      {!selected && <label>Command source<select value={launchMode} onChange={(event) => {
        const next = event.target.value as StdioLaunchMode;
        setLaunchMode(next);
        setCommand(next === "npx" ? "npx" : "");
      }}><option value="npx">npx (download/cache on demand)</option><option value="npm_global">npm global (install once)</option><option value="custom">Custom command</option></select></label>}
      {launchMode === "npm_global" && !selected ? <><label>NPM package<input required value={npmPackage} onChange={(event) => setNpmPackage(event.target.value)} placeholder="@modelcontextprotocol/server-filesystem" /><small>Installed globally when you save. HyperAgent resolves the package executable automatically.</small></label><label>Executable command (optional)<input value={command} onChange={(event) => setCommand(event.target.value)} placeholder="Leave blank to detect automatically" /><small>Only needed when the package exposes more than one executable.</small></label></> : <label>Command<input required value={command} onChange={(event) => setCommand(event.target.value)} placeholder={launchMode === "npx" ? "npx" : "mcp-server-filesystem"} /></label>}
      <label>Arguments<textarea value={args} onChange={(event) => setArgs(event.target.value)} placeholder={launchMode === "npx" ? "-y&#10;@modelcontextprotocol/server-filesystem&#10;C:\\workspace" : "C:\\workspace"} /></label>
      <label><span className="mcp-field-label">Environment variables{canRevealSensitive && <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={valuesDirty ? "Save environment changes before changing sensitive-value visibility" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} aria-label={valuesDirty ? "Save environment changes before changing sensitive-value visibility" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} disabled={loadingValues || valuesDirty}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>}</span><textarea value={env} onChange={(event) => setEnv(event.target.value)} placeholder="ROOT=C:\\workspace&#10;TOKEN=${MCP_TOKEN}" disabled={loadingValues} /><small>Use KEY=value lines. Sensitive values are masked until shown; keep `***` to preserve a hidden value.</small></label>
    </> : <>
      <label>Server URL<input required type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://example.test/mcp" /></label>
      <label><span className="mcp-field-label">HTTP headers{canRevealSensitive && <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={valuesDirty ? "Save header changes before changing sensitive-value visibility" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} aria-label={valuesDirty ? "Save header changes before changing sensitive-value visibility" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} disabled={loadingValues || valuesDirty}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>}</span><textarea value={headers} onChange={(event) => setHeaders(event.target.value)} placeholder="Authorization=Bearer your-token" disabled={loadingValues} /><small>Use KEY=value lines. Direct values follow standard MCP configuration and are masked until shown. Environment references such as ${"${MCP_TOKEN}"} remain supported; keep `***` to preserve a hidden value.</small></label>
    </>}
    <label className="mcp-check"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> Enabled for future explicit Run selection</label>
    <label className="mcp-check"><input type="checkbox" checked={trusted} onChange={(event) => setTrusted(event.target.checked)} /> Trusted to connect</label>
    <label>Tool allow-list<textarea value={allowlist} onChange={(event) => setAllowlist(event.target.value)} placeholder="read_file" /></label>
    <label>Tool deny-list<textarea value={denylist} onChange={(event) => setDenylist(event.target.value)} placeholder="delete_file" /></label>
  </>;
}

type McpJsonEditorProps = {
  value: string;
  onChange: (value: string) => void;
  revealSensitive: boolean;
  loading: boolean;
  dirty: boolean;
  blocked: boolean;
  onToggleSensitive: () => void;
  onSave: () => void;
  saving: boolean;
};

function McpJsonEditor({
  value,
  onChange,
  revealSensitive,
  loading,
  dirty,
  blocked,
  onToggleSensitive,
  onSave,
  saving,
}: McpJsonEditorProps) {
  const visibilityBlocked = dirty || blocked;
  return <section className="mcp-json-editor" aria-labelledby="mcp-json-editor-title">
    <div className="mcp-json-heading">
      <div><span className="eyebrow" id="mcp-json-editor-title">INSTALLED JSON</span><small>Edit the persisted server entry directly. Changes are validated before saving.</small></div>
      <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={visibilityBlocked ? "Save or discard JSON and environment changes first" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} aria-label={visibilityBlocked ? "Save or discard JSON and environment changes first" : revealSensitive ? "Hide sensitive values" : "Show sensitive values"} disabled={loading || visibilityBlocked}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>
    </div>
    <textarea className="mcp-json-textarea" value={value} onChange={(event) => onChange(event.target.value)} disabled={loading} spellCheck={false} aria-label="Installed MCP server JSON" />
    <div className="mcp-json-footer">
      <small>Sensitive environment and header values are masked as <code>***</code> until revealed. Masked values are preserved on save.</small>
      <button type="button" className="primary" onClick={onSave} disabled={loading || saving || !dirty || blocked}><Save size={14} />{saving ? "Saving JSON..." : "Save installed JSON"}</button>
    </div>
  </section>;
}
