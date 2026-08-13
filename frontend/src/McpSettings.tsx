import { FormEvent, useEffect, useMemo, useState } from "react";
import { Check, CircleAlert, ExternalLink, Plus, RefreshCw, Server, Trash2, Wifi } from "lucide-react";
import { api, McpCatalog, McpScope, McpServerDescriptor, McpServerInput, McpTransport, Project } from "./api";
import "./McpSettings.css";

type Selection = { scope: McpScope; serverId: string } | null;

function scopeTitle(scope: McpScope, project: Project | null) {
  return scope === "global" ? "Global MCP servers" : `Project MCP servers${project ? `: ${project.display_name}` : ""}`;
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

function mappingText(value: Record<string, string>) {
  return Object.entries(value).map(([key, item]) => `${key}=${item}`).join("\n");
}

export function McpSettings({ project }: { project: Project | null }) {
  const [scope, setScope] = useState<McpScope>("global");
  const [catalog, setCatalog] = useState<McpCatalog | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [editing, setEditing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [serverId, setServerId] = useState("");
  const [transport, setTransport] = useState<McpTransport>("stdio");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [url, setUrl] = useState("");
  const [env, setEnv] = useState("");
  const [headers, setHeaders] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [trusted, setTrusted] = useState(false);
  const [allowlist, setAllowlist] = useState("");
  const [denylist, setDenylist] = useState("");
  const [importPath, setImportPath] = useState("");
  const [discovery, setDiscovery] = useState<McpCatalog["servers"][number] | null>(null);

  const projectId = project?.id;
  const servers = useMemo(() => (catalog?.servers || []).filter((item) => item.scope === scope), [catalog, scope]);
  const selected = selection ? (catalog?.servers || []).find((item) => item.scope === selection.scope && item.server_id === selection.serverId) || null : null;

  async function load() {
    setLoading(true);
    setError(null);
    try { setCatalog(await api.mcpServers(projectId)); } catch (reason) { setError((reason as Error).message); } finally { setLoading(false); }
  }

  useEffect(() => { setCatalog(null); setSelection(null); setEditing(false); void load(); }, [projectId]);

  function resetForm(next?: McpServerDescriptor | null) {
    setServerId(next?.server_id || "");
    setTransport(next?.transport || "stdio");
    setCommand(next?.command || "");
    setArgs(next?.args.join("\n") || "");
    setUrl(next?.url || "");
    setEnv("");
    setHeaders("");
    setEnabled(next?.enabled || false);
    setTrusted(next?.trusted || false);
    setAllowlist(next?.tool_allowlist.join("\n") || "");
    setDenylist(next?.tool_denylist.join("\n") || "");
    setDiscovery(null);
  }

  function addServer() { setSelection(null); resetForm(); setEditing(true); setError(null); }

  function selectServer(next: McpServerDescriptor) { setSelection({ scope: next.scope, serverId: next.server_id }); resetForm(next); setEditing(true); setError(null); }

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true); setError(null);
    try {
      const input: McpServerInput = { scope, server_id: serverId.trim(), project_id: scope === "project" ? projectId : undefined, transport, command: transport === "stdio" ? command.trim() : undefined, args: transport === "stdio" ? splitLines(args) : [], url: transport === "stdio" ? undefined : url.trim(), env: transport === "stdio" ? parseMapping(env) : {}, headers: transport === "stdio" ? {} : parseMapping(headers), enabled, trusted, tool_allowlist: splitLines(allowlist), tool_denylist: splitLines(denylist), replace: Boolean(selection) };
      await api.saveMcpServer(input);
      await load();
      setSelection({ scope, serverId: input.server_id });
    } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); }
  }

  async function remove() {
    if (!selected) return;
    setSaving(true); setError(null);
    try { await api.deleteMcpServer(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined); setSelection(null); setEditing(false); await load(); } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); }
  }

  async function testConnection() {
    if (!selected) return;
    setTesting(true); setError(null);
    try { const result = await api.testMcpServer(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined); setDiscovery({ ...selected, status: "ready", error: `${result.discovery.tools.length} tools, ${result.discovery.prompts.length} prompts, ${result.discovery.resources.length} resources` }); } catch (reason) { setError((reason as Error).message); } finally { setTesting(false); }
  }

  async function importConfig() {
    if (!importPath.trim()) return;
    setSaving(true); setError(null);
    try { await api.importMcpServers({ scope, source_path: importPath.trim(), project_id: scope === "project" ? projectId : undefined }); setImportPath(""); await load(); } catch (reason) { setError((reason as Error).message); } finally { setSaving(false); }
  }

  return <section className="settings-page mcp-settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">AGENT EXTENSIONS</span><h1>MCP servers</h1><p>Manage trusted external tool providers. Servers are only connected when a Run explicitly loads them.</p></div><button type="button" className="mcp-icon-button" onClick={() => void load()} title="Refresh MCP catalog" aria-label="Refresh MCP catalog" disabled={loading}><RefreshCw size={16} /></button></header>
    <div className="mcp-scope-tabs" role="tablist" aria-label="MCP scope"><button type="button" role="tab" aria-selected={scope === "global"} className={scope === "global" ? "selected" : ""} onClick={() => { setScope("global"); setSelection(null); setEditing(false); }}>Global</button><button type="button" role="tab" aria-selected={scope === "project"} className={scope === "project" ? "selected" : ""} onClick={() => { if (projectId) { setScope("project"); setSelection(null); setEditing(false); } }} disabled={!projectId}>Project{project ? `: ${project.display_name}` : ""}</button></div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="mcp-settings-layout">
      <section className="mcp-catalog" aria-label={scopeTitle(scope, project)}><div className="mcp-catalog-heading"><span>{scopeTitle(scope, project)}</span><div><span>{loading ? "Loading" : `${servers.length} configured`}</span><button type="button" className="mcp-catalog-add" onClick={addServer} title="Add MCP server" aria-label="Add MCP server"><Plus size={15} /></button></div></div><div className="mcp-list">{!loading && servers.length === 0 && <p className="mcp-empty">No MCP servers found in this scope.</p>}{servers.map((item) => <button type="button" key={item.server_id} className={`mcp-list-item ${selection?.scope === item.scope && selection.serverId === item.server_id ? "selected" : ""}`} onClick={() => selectServer(item)}><span className="mcp-list-name"><Server size={15} />{item.server_id}</span><span className="mcp-list-meta"><span>{item.transport || "invalid"}</span><span>{item.source}</span>{item.enabled && <span className="mcp-enabled">enabled</span>}{item.trusted && <span className="mcp-trusted">trusted</span>}</span></button>)}</div><div className="mcp-import"><label>Import JSON path<input value={importPath} onChange={(event) => setImportPath(event.target.value)} placeholder="C:\\config\\mcp.json" /></label><button type="button" onClick={() => void importConfig()} disabled={saving || !importPath.trim()}>Import</button></div></section>
      <form className="mcp-detail" onSubmit={save}>{editing ? <><div className="mcp-detail-heading"><div><span className="eyebrow">{selected ? "EDIT SERVER" : "NEW SERVER"}</span><h2>{selected?.server_id || "Add MCP server"}</h2></div>{selected && <div className="mcp-detail-actions"><button type="button" onClick={() => void testConnection()} disabled={testing || selected.status !== "ready"} title="Test connection" aria-label="Test connection"><Wifi size={15} /></button><button type="button" onClick={() => void remove()} disabled={saving} className="danger" title="Delete MCP server" aria-label="Delete MCP server"><Trash2 size={15} /></button></div>}</div><label>Server ID<input required pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,127}" value={serverId} onChange={(event) => setServerId(event.target.value)} disabled={Boolean(selected)} placeholder="filesystem" /></label><label>Transport<select value={transport} onChange={(event) => setTransport(event.target.value as McpTransport)}><option value="stdio">stdio</option><option value="sse">sse</option><option value="streamable_http">streamable_http</option></select></label>{transport === "stdio" ? <><label>Command<input required value={command} onChange={(event) => setCommand(event.target.value)} placeholder="npx" /></label><label>Arguments<textarea value={args} onChange={(event) => setArgs(event.target.value)} placeholder="-y&#10;@modelcontextprotocol/server-filesystem" /></label><label>Environment references<textarea value={env} onChange={(event) => setEnv(event.target.value)} placeholder="ROOT=C:\\workspace&#10;TOKEN=${MCP_TOKEN}" /><small>Use KEY=value lines. Sensitive values must be {"${ENV_VAR}"}.</small></label></> : <><label>Server URL<input required type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://example.test/mcp" /></label><label>Header references<textarea value={headers} onChange={(event) => setHeaders(event.target.value)} placeholder="Authorization=Bearer ${MCP_TOKEN}" /><small>Use KEY=value lines. Secrets must come from environment references.</small></label></>}<label className="mcp-check"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> Enabled for future explicit Run selection</label><label className="mcp-check"><input type="checkbox" checked={trusted} onChange={(event) => setTrusted(event.target.checked)} /> Trusted to connect</label><label>Tool allow-list<textarea value={allowlist} onChange={(event) => setAllowlist(event.target.value)} placeholder="read_file" /></label><label>Tool deny-list<textarea value={denylist} onChange={(event) => setDenylist(event.target.value)} placeholder="delete_file" /></label>{discovery && <div className="mcp-discovery"><Check size={15} /> Connection succeeded: {discovery.error}</div>}<footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving}>{saving ? "Saving..." : "Save MCP server"}</button></footer></> : <div className="mcp-empty-detail"><CircleAlert size={18} /><p>Select an MCP server or add a new one.</p></div>}</form>
    </div>
  </section>;
}
