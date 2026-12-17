import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Download, Eye, EyeOff, FileInput, FilePenLine, FolderOpen, Grid2X2Plus, Plus, RefreshCw, Save, Trash2, Wifi, X } from "lucide-react";
import { api, McpCatalog, McpConnection, McpDiscovery, McpScope, McpServerConfigDocument, McpServerConfigValues, McpServerDescriptor, McpServerInput, McpTransport, Project } from "./api";
import "./McpSettings.css";
import { type MessageKey, useI18n } from "./i18n";
import { IS_WEB_MODE } from "./product";

type Selection = { scope: McpScope; serverId: string } | null;
type AddMode = "manual" | "import";
type EditMode = "form" | "json" | "catalog";
type StdioLaunchMode = "npx" | "npm_global" | "custom";
type MappingEntry = { id: number; key: string; value: string };
type EditorSnapshot = {
  server: McpServerDescriptor;
  values?: { data: McpServerConfigValues; revealSensitive: boolean };
  config?: { data: McpServerConfigDocument; revealSensitive: boolean };
};

let mappingEntryId = 0;

function createMappingEntry(key = "", value = ""): MappingEntry {
  mappingEntryId += 1;
  return { id: mappingEntryId, key, value };
}

function scopeTitle(scope: McpScope, project: Project | null, translate: (key: MessageKey, values?: Record<string, string | number>) => string) {
  return scope === "global" ? translate("mcp.globalServers") : translate("mcp.projectServers", { suffix: project ? `: ${project.display_name}` : "" });
}

function addTarget(scope: McpScope, project: Project | null, translate: (key: MessageKey, values?: Record<string, string | number>) => string) {
  return scope === "global" ? translate("mcp.global") : translate("mcp.project", { name: project?.display_name || translate("mcp.currentProject") });
}

function discoveryDateLabel(value: string | null | undefined, translate: (key: MessageKey, values?: Record<string, string | number>) => string, formatDateTime: (value: Date | string | number) => string) {
  if (!value) return translate("mcp.notPersisted");
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : translate("mcp.discovered", { date: formatDateTime(date) });
}

function splitLines(value: string) {
  return value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
}

function parseMapping(value: string, translate: (key: MessageKey, values?: Record<string, string | number>) => string) {
  const result: Record<string, string> = {};
  for (const line of splitLines(value)) {
    const separator = line.indexOf("=");
    if (separator <= 0) throw new Error(translate("mcp.keyValueRequired", { line }));
    result[line.slice(0, separator).trim()] = line.slice(separator + 1).trim();
  }
  return result;
}

function mappingEntries(values: Record<string, string>) {
  return Object.entries(values).map(([key, value]) => createMappingEntry(key, value));
}

function mappingRecord(entries: MappingEntry[], translate: (key: MessageKey, values?: Record<string, string | number>) => string) {
  const result: Record<string, string> = {};
  for (const entry of entries) {
    const key = entry.key.trim();
    if (!key) throw new Error(translate("mcp.environmentVariableNameRequired"));
    if (Object.hasOwn(result, key)) throw new Error(translate("mcp.environmentVariableNameDuplicate", { name: key }));
    result[key] = entry.value;
  }
  return result;
}

function formatMapping(values: Record<string, string>) {
  return Object.entries(values).map(([key, value]) => `${key}=${value}`).join("\n");
}

function formatJsonConfig(config: Record<string, unknown>) {
  return JSON.stringify(config, null, 2);
}

function completeMcpImportDocument(content: string) {
  try {
    const parsed: unknown = JSON.parse(content);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return content;
    const config = parsed as Record<string, unknown>;
    if (Object.hasOwn(config, "mcpServers") || typeof config.command !== "string") return content;

    const args = Array.isArray(config.args) ? config.args.filter((value): value is string => typeof value === "string") : [];
    const packageArgument = args.find((value) => !value.startsWith("-"));
    const packageName = packageArgument?.replace(/@[^@/]+$/, "").split("/").pop();
    const serverId = packageName?.replace(/[^A-Za-z0-9._-]/g, "-").replace(/^[^A-Za-z0-9]+/, "") || "mcp-server";
    return formatJsonConfig({ mcpServers: { [serverId]: config } });
  } catch {
    return content;
  }
}

function exportMcpDocument(serverId: string, configText: string) {
  try {
    const parsed = JSON.parse(configText) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return "";
    let serverConfig = parsed as Record<string, unknown>;
    if (Object.hasOwn(serverConfig, "mcpServers")) {
      const servers = serverConfig.mcpServers;
      if (!servers || typeof servers !== "object" || Array.isArray(servers)) return "";
      const selectedConfig = (servers as Record<string, unknown>)[serverId];
      if (!selectedConfig || typeof selectedConfig !== "object" || Array.isArray(selectedConfig)) return "";
      serverConfig = selectedConfig as Record<string, unknown>;
    }
    const managementFields = new Set([
      "enabled",
      "trusted",
      "reuseScope",
      "toolAllowlist",
      "toolDenylist",
      "launchMode",
      "npmPackage",
      "npmGlobalBin",
    ]);
    const config = Object.fromEntries(Object.entries(serverConfig).filter(([key]) => !managementFields.has(key)));
    return JSON.stringify({ mcpServers: { [serverId]: config } }, null, 2);
  } catch {
    return "";
  }
}

const MCP_IMPORT_TEMPLATES = [
  {
    id: "stdio",
    label: "stdio",
    descriptionKey: "mcp.templateLocalCommand",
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
    descriptionKey: "mcp.templateRemoteSse",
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
    descriptionKey: "mcp.templateRemoteMcp",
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

export function McpSettings({ project, canManageGlobal = true }: { project: Project | null; canManageGlobal?: boolean }) {
  const { t, formatDateTime } = useI18n();
  const [scope, setScope] = useState<McpScope>(canManageGlobal ? "global" : "project");
  const [catalog, setCatalog] = useState<McpCatalog | null>(null);
  const [selection, setSelection] = useState<Selection>(null);
  const [addMode, setAddMode] = useState<AddMode>("import");
  const [editMode, setEditMode] = useState<EditMode>("json");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [serverId, setServerId] = useState("");
  const [transport, setTransport] = useState<McpTransport>("stdio");
  const [launchMode, setLaunchMode] = useState<StdioLaunchMode>("npx");
  const [reuseScope, setReuseScope] = useState<"conversation" | "project">("conversation");
  const [npmPackage, setNpmPackage] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [url, setUrl] = useState("");
  const [env, setEnv] = useState<MappingEntry[]>([]);
  const [headers, setHeaders] = useState("");
  const [revealSensitive, setRevealSensitive] = useState(false);
  const [loadingValues, setLoadingValues] = useState(false);
  const [valuesDirty, setValuesDirty] = useState(false);
  const [formDirty, setFormDirty] = useState(false);
  const [configText, setConfigText] = useState("");
  const [configRevealSensitive, setConfigRevealSensitive] = useState(false);
  const [configDirty, setConfigDirty] = useState(false);
  const [loadingConfig, setLoadingConfig] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [openingConfig, setOpeningConfig] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [trusted, setTrusted] = useState(false);
  const [allowlist, setAllowlist] = useState("");
  const [denylist, setDenylist] = useState("");
  const [importPath, setImportPath] = useState("");
  const [importText, setImportText] = useState("");
  const uploadedImportInputRef = useRef<HTMLInputElement>(null);
  const [discovery, setDiscovery] = useState<McpDiscovery | null>(null);
  const [connections, setConnections] = useState<McpConnection[]>([]);
  const [loadingConnections, setLoadingConnections] = useState(false);
  const [closingConnection, setClosingConnection] = useState<string | null>(null);
  const [closingAllConnections, setClosingAllConnections] = useState(false);
  const editorSnapshot = useRef<EditorSnapshot | null>(null);

  const projectId = project?.id;
  const servers = useMemo(() => (catalog?.servers || []).filter((item) => item.scope === scope), [catalog, scope]);
  const selected = selection ? (catalog?.servers || []).find((item) => item.scope === selection.scope && item.server_id === selection.serverId) || null : null;
  const capabilityCount = discovery?.discovery
    ? discovery.discovery.tools.length + discovery.discovery.prompts.length + discovery.discovery.resources.length
    : 0;
  const capabilityTabLabel = discovery?.discovery
    ? t("mcp.capabilityCatalogWithCount", { count: capabilityCount })
    : t("mcp.capabilityCatalog");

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
    setReuseScope(next?.reuse_scope === "project" ? "project" : "conversation");
    setNpmPackage(next?.npm_package || "");
    setUrl(next?.url || "");
    setEnv([]);
    setHeaders("");
    setRevealSensitive(false);
    setValuesDirty(false);
    setFormDirty(false);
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
    setConnections([]);
  }

  function beginAdd(mode: AddMode = "import") {
    editorSnapshot.current = null;
    setSelection(null);
    setEditMode("form");
    resetForm();
    setAddMode(mode);
    setError(null);
  }

  useEffect(() => {
    if (!canManageGlobal) setScope("project");
  }, [canManageGlobal]);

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
    editorSnapshot.current = { server: next };
    setSelection({ scope: next.scope, serverId: next.server_id });
    setEditMode("json");
    resetForm(next);
    setError(null);
    void Promise.all([loadServerValues(next, false), loadServerConfig(next, false), loadServerDiscovery(next), loadServerConnections(next)]);
  }

  async function loadServerConnections(next: McpServerDescriptor) {
    if (next.transport !== "stdio") {
      setConnections([]);
      return;
    }
    setLoadingConnections(true);
    try {
      const rows = await api.mcpServerConnections(next.scope, next.server_id, next.scope === "project" ? projectId : undefined);
      if (editorSnapshot.current?.server.scope === next.scope && editorSnapshot.current.server.server_id === next.server_id) setConnections(rows);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoadingConnections(false);
    }
  }

  async function closeConnection(connectionId: string) {
    if (!selected || selected.transport !== "stdio") return;
    setClosingConnection(connectionId);
    setError(null);
    try {
      const result = await api.closeMcpServerConnection(selected.scope, selected.server_id, connectionId, selected.scope === "project" ? projectId : undefined);
      setConnections(result.connections);
    } catch (reason) {
      setError((reason as Error).message);
      await loadServerConnections(selected);
    } finally {
      setClosingConnection(null);
    }
  }

  async function closeAllConnections() {
    if (!selected || selected.transport !== "stdio" || !connections.length) return;
    setClosingAllConnections(true);
    setError(null);
    try {
      const result = await api.closeAllMcpServerConnections(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined);
      setConnections(result.connections);
    } catch (reason) {
      setError((reason as Error).message);
      await loadServerConnections(selected);
    } finally {
      setClosingAllConnections(false);
    }
  }

  function applyServerValues(values: McpServerConfigValues, reveal: boolean) {
    setEnv(mappingEntries(values.env));
    setHeaders(formatMapping(values.headers));
    setRevealSensitive(reveal);
    setValuesDirty(false);
    setFormDirty(false);
  }

  async function loadServerValues(next: McpServerDescriptor, reveal: boolean) {
    setLoadingValues(true);
    try {
      const values = await api.mcpServerSettings(next.scope, next.server_id, next.scope === "project" ? projectId : undefined, reveal);
      if (editorSnapshot.current?.server.scope === next.scope && editorSnapshot.current.server.server_id === next.server_id) {
        editorSnapshot.current.values = { data: values, revealSensitive: reveal };
      }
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
      if (editorSnapshot.current?.server.scope === next.scope && editorSnapshot.current.server.server_id === next.server_id) {
        editorSnapshot.current.config = { data: document, revealSensitive: reveal };
      }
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

  async function refreshSelectedServer(next: McpServerDescriptor) {
    editorSnapshot.current = { server: next };
    await load();
    setSelection({ scope: next.scope, serverId: next.server_id });
    setEditMode("json");
    setValuesDirty(false);
    setFormDirty(false);
    setConfigDirty(false);
    await Promise.all([
      loadServerValues(next, false),
      loadServerConfig(next, false),
      loadServerDiscovery(next),
      loadServerConnections(next),
    ]);
  }

  async function toggleSensitiveValues() {
    if (!selected || formDirty) return;
    setError(null);
    await loadServerValues(selected, !revealSensitive);
  }

  async function toggleConfigSensitiveValues() {
    if (!selected || configDirty || formDirty) return;
    setError(null);
    await loadServerConfig(selected, !configRevealSensitive);
  }

  async function saveConfigDocument() {
    if (!selected || !configDirty || formDirty) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(configText);
    } catch {
      setError(t("mcp.invalidJson"));
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setError(t("mcp.invalidServerJson"));
      return;
    }
    const document = parsed as Record<string, unknown>;
    if (Object.hasOwn(document, "mcpServers")) {
      const servers = document.mcpServers;
      if (!servers || typeof servers !== "object" || Array.isArray(servers)) {
        setError(t("mcp.invalidImportDocument"));
        return;
      }
      const serverConfig = (servers as Record<string, unknown>)[selected.server_id];
      if (!serverConfig || typeof serverConfig !== "object" || Array.isArray(serverConfig)) {
        setError(t("mcp.serverJsonEntryMissing", { server: selected.server_id }));
        return;
      }
      parsed = serverConfig;
    }
    setSavingConfig(true);
    setError(null);
    try {
      const saved = await api.saveMcpServerConfig(selected.scope, selected.server_id, parsed as Record<string, unknown>, selected.scope === "project" ? projectId : undefined);
      await refreshSelectedServer(saved);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSavingConfig(false);
    }
  }

  async function openConfigFile() {
    if (!selected) return;
    setOpeningConfig(true);
    setError(null);
    try {
      await api.openMcpServerConfig(selected.scope, selected.server_id, selected.scope === "project" ? projectId : undefined);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setOpeningConfig(false);
    }
  }

  function chooseEditMode(next: EditMode) {
    if (next === editMode) return;
    const snapshot = editorSnapshot.current;
    if (formDirty || configDirty) {
      // Each editor keeps the last persisted snapshot. Switching modes discards
      // both drafts so the target mode never inherits unsaved changes.
      if (snapshot) {
        const persistedDiscovery = discovery;
        resetForm(snapshot.server);
        if (snapshot.values) applyServerValues(snapshot.values.data, snapshot.values.revealSensitive);
        if (snapshot.config) applyServerConfig(snapshot.config.data, snapshot.config.revealSensitive);
        setDiscovery(persistedDiscovery);
      }
    }
    setError(null);
    setEditMode(next);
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
        env: mappingRecord(env, t),
        headers: transport === "stdio" ? {} : parseMapping(headers, t),
        enabled,
        trusted,
        reuse_scope: transport === "stdio" ? reuseScope : "conversation",
        tool_allowlist: splitLines(allowlist),
        tool_denylist: splitLines(denylist),
        replace: Boolean(selection),
        replace_env: Boolean(selection),
        replace_headers: Boolean(selection && transport !== "stdio"),
      };
      const saved = transport === "stdio" && launchMode === "npm_global" && !selection
        ? await api.installMcpNpmGlobal({ package_name: npmPackage.trim(), ...(command.trim() ? { command: command.trim() } : {}), server: input })
        : await api.saveMcpServer(input);
      await refreshSelectedServer(saved);
      if (!selection && saved.status === "ready" && saved.enabled && saved.trusted) {
        void refreshDiscovery(saved, true);
      }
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

  async function refreshDiscovery(next: McpServerDescriptor | null = selected, automatic = false) {
    if (!next) return;
    setTesting(true);
    setError(null);
    try {
      const result = await api.refreshMcpServer(next.scope, next.server_id, next.scope === "project" ? projectId : undefined);
      if (editorSnapshot.current?.server.scope === next.scope && editorSnapshot.current.server.server_id === next.server_id) {
        setDiscovery({ ...result, persisted: true });
      }
    } catch (reason) {
      const message = (reason as Error).message;
      setError(automatic ? t("mcp.autoRefreshFailed", { error: message }) : message);
    } finally {
      setTesting(false);
    }
  }

  async function saveImportDocument() {
    let document: unknown;
    try {
      const completedText = completeMcpImportDocument(importText);
      if (completedText !== importText) setImportText(completedText);
      document = JSON.parse(completedText);
    } catch {
      setError(t("mcp.invalidImportJson"));
      return;
    }
    if (!document || typeof document !== "object" || Array.isArray(document)) {
      setError(t("mcp.invalidImportDocument"));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const importedCatalog = await api.importMcpDocument({
        scope,
        document: document as Record<string, unknown>,
        project_id: scope === "project" ? projectId : undefined,
      });
      setCatalog(importedCatalog);
      const incomingServers = (document as Record<string, unknown>).mcpServers;
      const incomingIds = incomingServers && typeof incomingServers === "object" && !Array.isArray(incomingServers)
        ? new Set(Object.keys(incomingServers))
        : new Set<string>();
      const importedServer = importedCatalog.servers.find((item) => item.scope === scope && incomingIds.has(item.server_id));
      if (importedServer) {
        selectServer(importedServer);
        if (importedServer.status === "ready" && importedServer.enabled && importedServer.trusted) {
          void refreshDiscovery(importedServer, true);
        }
      }
      else beginAdd("import");
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function readUploadedImportFile(file?: File) {
    if (!file) return;
    setImportPath(file.name);
    if (!file.name.toLowerCase().endsWith(".json") || file.size > 2 * 1024 * 1024) {
      setError(t("mcp.invalidImportJson"));
      return;
    }
    try {
      setImportText(completeMcpImportDocument(await file.text()));
      setImportPath(file.name);
      setError(null);
    } catch {
      setError(t("mcp.invalidImportJson"));
    }
  }

  async function chooseImportFile() {
    setError(null);
    try {
      const selectedPath = await api.chooseMcpFile();
      if (!selectedPath) return;
      setImportPath(selectedPath);
      const result = await api.readMcpImportFile(selectedPath);
      setImportText(completeMcpImportDocument(result.content));
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function loadImportPath() {
    if (!importPath.trim()) return;
    setError(null);
    try {
      const result = await api.readMcpImportFile(importPath.trim());
      setImportText(completeMcpImportDocument(result.content));
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  return <section className="settings-page mcp-settings-page">
    <header className="settings-page-header mcp-settings-header">
      <div><span className="eyebrow">{t("mcp.agentExtensions")}</span><h1>{t("mcp.servers")}</h1><p>{t("mcp.description")}</p></div>
      <button type="button" className="mcp-icon-button" onClick={() => void load()} title={t("mcp.refreshCatalog")} aria-label={t("mcp.refreshCatalog")} disabled={loading}><RefreshCw size={16} /></button>
    </header>

    <div className="mcp-scope-tabs" role="tablist" aria-label={t("mcp.scope")}>
      {canManageGlobal && <button type="button" role="tab" aria-selected={scope === "global"} className={scope === "global" ? "selected" : ""} onClick={() => chooseScope("global")}>{t("mcp.global")}</button>}
      <button type="button" role="tab" aria-selected={scope === "project"} className={scope === "project" ? "selected" : ""} onClick={() => chooseScope("project")}>{t("mcp.project", { name: project?.display_name || t("mcp.currentProject") })}</button>
    </div>

    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="mcp-settings-layout">
      <section className="mcp-catalog" aria-label={scopeTitle(scope, project, t)}>
        <div className="mcp-catalog-heading">
          <span>{scopeTitle(scope, project, t)}</span>
          <div><span>{loading ? t("common.loading") : t("mcp.configured", { count: servers.length })}</span><button type="button" className="mcp-catalog-add" onClick={() => beginAdd()} title={t("mcp.addServer")} aria-label={t("mcp.addServer")}><Plus size={15} /></button></div>
        </div>
        <div className="mcp-list">
          {!loading && servers.length === 0 && <p className="mcp-empty">{t("mcp.empty")}</p>}
          {servers.map((item) => <button type="button" key={item.server_id} className={`mcp-list-item ${selection?.scope === item.scope && selection.serverId === item.server_id ? "selected" : ""}`} onClick={() => selectServer(item)}>
            <span className="mcp-list-name"><Grid2X2Plus size={15} />{item.server_id}</span>
            <span className="mcp-list-meta"><span>{item.transport || t("mcp.invalid")}</span><span>{item.source}</span>{item.enabled && <span className="mcp-enabled">{t("common.enabled")}</span>}{item.trusted && <span className="mcp-trusted">{t("mcp.trusted")}</span>}</span>
          </button>)}
        </div>
      </section>

      <section className="mcp-detail">
        {selected ? <><form onSubmit={save}>
          <div className="mcp-detail-heading">
              <div><span className="eyebrow">{t("mcp.editServer")}</span><h2>{selected.server_id}</h2></div>
              <div className="mcp-detail-actions">
                <button type="button" onClick={() => void testConnection()} disabled={testing || selected.status !== "ready"} title={t("mcp.testConnection")} aria-label={t("mcp.testConnection")}><Wifi size={15} /></button>
                {!IS_WEB_MODE && <button type="button" onClick={() => void openConfigFile()} disabled={openingConfig || formDirty || configDirty} title={formDirty || configDirty ? t("mcp.saveOrDiscardFirst") : t("mcp.openConfigFile")} aria-label={t("mcp.openConfigFile")}><FilePenLine size={15} /></button>}
                <button type="button" onClick={() => void remove()} disabled={saving} className="danger" title={t("mcp.deleteServer")} aria-label={t("mcp.deleteServer")}><Trash2 size={15} /></button>
              </div>
          </div>
          <div className="mcp-source-tabs" role="tablist" aria-label={t("mcp.editMode")}>
            <button type="button" role="tab" aria-selected={editMode === "json"} className={editMode === "json" ? "selected" : ""} onClick={() => chooseEditMode("json")}>{t("mcp.jsonConfiguration")}</button>
            <button type="button" role="tab" aria-selected={editMode === "form"} className={editMode === "form" ? "selected" : ""} onClick={() => chooseEditMode("form")}>{t("mcp.basicConfiguration")}</button>
            <button type="button" role="tab" aria-selected={editMode === "catalog"} className={editMode === "catalog" ? "selected" : ""} onClick={() => chooseEditMode("catalog")}>{capabilityTabLabel}</button>
          </div>
          {selected.transport === "stdio" && <section className="mcp-connections" aria-label={t("mcp.connections")}>
            <div className="mcp-connections-heading">
              <div><span className="eyebrow">{t("mcp.connections")}</span><strong>{loadingConnections ? t("common.loading") : t("mcp.connectionsCount", { count: connections.length })}</strong></div>
              <div>
                <button type="button" className="mcp-inline-icon" onClick={() => void loadServerConnections(selected)} disabled={loadingConnections || closingAllConnections} title={t("mcp.refreshConnections")} aria-label={t("mcp.refreshConnections")}><RefreshCw size={15} /></button>
                <button type="button" className="mcp-close-all" onClick={() => void closeAllConnections()} disabled={!connections.length || closingAllConnections || Boolean(closingConnection)}>{closingAllConnections ? t("mcp.closing") : t("mcp.closeAllConnections")}</button>
              </div>
            </div>
            <p className="mcp-connections-help">{t("mcp.connectionsHelp")}</p>
            {!loadingConnections && connections.length === 0 ? <p className="mcp-discovery-empty">{t("mcp.noConnections")}</p> : <ul className="mcp-connection-list">
              {connections.map((connection) => <li key={connection.connection_id}>
                <div className="mcp-connection-info">
                  <strong>{connection.reuse_scope === "project" ? t("mcp.projectConnectionOwner", { name: connection.project_name }) : t("mcp.conversationConnectionOwner", { title: connection.conversation_title || t("mcp.unknownConversation"), project: connection.project_name })}</strong>
                  <span>{t(`mcp.connectionState.${connection.state}` as MessageKey)} · {connection.healthy ? t("mcp.connectionHealthy") : t("mcp.connectionUnhealthy")}</span>
                  <small>{t("mcp.connectionActivity", { runs: connection.active_runs, calls: connection.active_calls })}</small>
                </div>
                <button type="button" className="mcp-connection-close" onClick={() => void closeConnection(connection.connection_id)} disabled={closingAllConnections || closingConnection === connection.connection_id || connection.state === "draining"} title={t("mcp.closeConnection")} aria-label={t("mcp.closeConnection")}><X size={16} /></button>
              </li>)}
            </ul>}
          </section>}
          {editMode === "form" ? <>
            <McpServerFields
              selected
              serverId={serverId} setServerId={(value) => { setServerId(value); setFormDirty(true); }}
              transport={transport} setTransport={(value) => { setTransport(value); setFormDirty(true); }}
              launchMode={launchMode} setLaunchMode={(value) => { setLaunchMode(value); setFormDirty(true); }}
              reuseScope={reuseScope} setReuseScope={(value) => { setReuseScope(value); setFormDirty(true); }}
              npmPackage={npmPackage} setNpmPackage={(value) => { setNpmPackage(value); setFormDirty(true); }}
              command={command} setCommand={(value) => { setCommand(value); setFormDirty(true); }}
              args={args} setArgs={(value) => { setArgs(value); setFormDirty(true); }}
              url={url} setUrl={(value) => { setUrl(value); setFormDirty(true); }}
              env={env} setEnv={(value) => { setEnv(value); setValuesDirty(true); setFormDirty(true); }}
              headers={headers} setHeaders={(value) => { setHeaders(value); setValuesDirty(true); setFormDirty(true); }}
              canRevealSensitive={Boolean(selected)} revealSensitive={revealSensitive} loadingValues={loadingValues} valuesDirty={valuesDirty} onToggleSensitive={() => void toggleSensitiveValues()}
              enabled={enabled} setEnabled={(value) => { setEnabled(value); setFormDirty(true); }}
              trusted={trusted} setTrusted={(value) => { setTrusted(value); setFormDirty(true); }}
              allowlist={allowlist} setAllowlist={(value) => { setAllowlist(value); setFormDirty(true); }}
              denylist={denylist} setDenylist={(value) => { setDenylist(value); setFormDirty(true); }}
            />
            <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving || loadingValues || loadingConfig || configDirty}>{saving ? t("common.saving") : t("mcp.saveServer")}</button></footer>
          </> : editMode === "json" ? <McpJsonEditor
            value={configText}
            exportValue={selected ? exportMcpDocument(selected.server_id, configText) : ""}
            serverId={selected?.server_id || "mcp-server"}
            onChange={(value) => { setConfigText(value); setConfigDirty(true); }}
            revealSensitive={configRevealSensitive}
            loading={loadingConfig}
            dirty={configDirty}
            blocked={formDirty}
            onToggleSensitive={() => void toggleConfigSensitiveValues()}
            onSave={() => void saveConfigDocument()}
            saving={savingConfig}
          /> : <section className={`mcp-discovery ${discovery?.status === "stale" ? "stale" : ""}`} aria-label={t("mcp.capabilityCatalog")}>
            <div className="mcp-discovery-heading">
              <div><span className="eyebrow">{t("mcp.capabilityCatalog")}</span><strong>{discovery?.discovery ? discovery.persisted === false ? t("mcp.connectionTest") : discovery.status === "stale" ? t("mcp.catalogStale") : t("mcp.catalogAvailable") : discovery?.status === "stale" ? t("mcp.catalogStale") : t("mcp.catalogNotLoaded")}</strong></div>
              <button type="button" className="mcp-inline-icon" onClick={() => void refreshDiscovery()} disabled={testing || selected.status !== "ready"} title={t("mcp.refreshCapabilityCatalog")} aria-label={t("mcp.refreshCapabilityCatalog")}><RefreshCw size={15} /></button>
            </div>
            {discovery?.discovery ? <>
              <span className="mcp-discovery-date">{discoveryDateLabel(discovery.discovered_at, t, formatDateTime)}</span>
              <div className="mcp-discovery-grid">
                <div><h3>{t("mcp.tools", { count: discovery.discovery.tools.length })}</h3>{discovery.discovery.tools.length ? <ul>{discovery.discovery.tools.map((tool) => <li key={tool.name}><strong>{tool.name}</strong>{tool.description && <span>{tool.description}</span>}</li>)}</ul> : <p>{t("mcp.noneDiscovered")}</p>}</div>
                <div><h3>{t("mcp.prompts", { count: discovery.discovery.prompts.length })}</h3>{discovery.discovery.prompts.length ? <ul>{discovery.discovery.prompts.map((prompt) => <li key={prompt.name}><strong>{prompt.name}</strong>{prompt.description && <span>{prompt.description}</span>}</li>)}</ul> : <p>{t("mcp.noneDiscovered")}</p>}</div>
                <div><h3>{t("mcp.resources", { count: discovery.discovery.resources.length })}</h3>{discovery.discovery.resources.length ? <ul>{discovery.discovery.resources.map((resource) => <li key={resource.uri}><strong>{resource.name || resource.uri}</strong><span>{resource.uri}</span></li>)}</ul> : <p>{t("mcp.noneDiscovered")}</p>}</div>
              </div>
            </> : <p className="mcp-discovery-empty">{discovery?.status === "stale" ? t("mcp.staleHelp") : t("mcp.catalogNotLoadedHelp")}</p>}
          </section>}
         </form>
         </> : <>
          <div className="mcp-detail-heading"><div><span className="eyebrow">{t("mcp.addServerHeading")}</span><h2>{t("mcp.addServerTo", { target: addTarget(scope, project, t) })}</h2></div></div>
          <div className="mcp-source-tabs" role="tablist" aria-label={t("mcp.serverSource")}>
            <button type="button" role="tab" aria-selected={addMode === "import"} className={addMode === "import" ? "selected" : ""} onClick={() => setAddMode("import")}>{t("mcp.importJson")}</button>
            <button type="button" role="tab" aria-selected={addMode === "manual"} className={addMode === "manual" ? "selected" : ""} onClick={() => setAddMode("manual")}>{t("mcp.manualConfiguration")}</button>
          </div>
          {addMode === "manual" ? <form onSubmit={save}>
            <McpServerFields
              selected={false}
              serverId={serverId} setServerId={setServerId}
              transport={transport} setTransport={setTransport}
              launchMode={launchMode} setLaunchMode={setLaunchMode}
              reuseScope={reuseScope} setReuseScope={setReuseScope}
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
            <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving}>{saving ? t("common.saving") : t("mcp.saveServer")}</button></footer>
          </form> : <form className="mcp-import-form" onSubmit={(event) => { event.preventDefault(); void saveImportDocument(); }}>
            <div className="mcp-import-heading"><span className="eyebrow">{t("mcp.json")}</span><p>{t("mcp.importDescription", { target: addTarget(scope, project, t) })}</p></div>
            {IS_WEB_MODE ? <div className="mcp-import-upload-field"><label htmlFor="mcp-upload-json-path">{t("mcp.importJson")}</label><input id="mcp-upload-json-path" className="mcp-import-path" type="text" readOnly value={importPath} onClick={() => uploadedImportInputRef.current?.click()} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); uploadedImportInputRef.current?.click(); } }} placeholder={t("mcp.chooseJsonPath")} /><input ref={uploadedImportInputRef} type="file" accept=".json,application/json" style={{ display: "none" }} onChange={(event) => void readUploadedImportFile(event.currentTarget.files?.[0])} /></div> : <label>{t("mcp.localJsonFile")}<span className="mcp-import-file-row"><input className="mcp-import-path" value={importPath} onChange={(event) => setImportPath(event.target.value)} onClick={() => { if (!importPath) void chooseImportFile(); }} placeholder={t("mcp.chooseJsonPath")} /><button type="button" className="mcp-inline-icon" onClick={() => void chooseImportFile()} title={t("mcp.chooseJson")} aria-label={t("mcp.chooseJson")}><FolderOpen size={15} /></button><button type="button" className="mcp-inline-icon" onClick={() => void loadImportPath()} disabled={!importPath.trim()} title={t("mcp.loadJson")} aria-label={t("mcp.loadJson")}><FileInput size={15} /></button></span></label>}
            <div className="mcp-import-templates" aria-label={t("mcp.templates")}><span>{t("mcp.templates")}</span><div>{MCP_IMPORT_TEMPLATES.map((template) => <button key={template.id} type="button" onClick={() => setImportText(formatJsonConfig(template.document))} title={t(template.descriptionKey)}>{template.label}</button>)}</div></div>
            <label>{t("mcp.json")}<textarea className="mcp-import-textarea" value={importText} onChange={(event) => setImportText(event.target.value)} onBlur={(event) => setImportText(completeMcpImportDocument(event.currentTarget.value))} spellCheck={false} placeholder={'{\n  "mcpServers": {}\n}'} /></label>
            <small>{t("mcp.importDefaults")}</small>
            <footer className="settings-save-footer"><button type="submit" className="primary" disabled={saving || !importText.trim()}><Save size={15} />{saving ? t("common.saving") : t("mcp.saveServers")}</button></footer>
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
  reuseScope: "conversation" | "project";
  setReuseScope: (value: "conversation" | "project") => void;
  npmPackage: string;
  setNpmPackage: (value: string) => void;
  command: string;
  setCommand: (value: string) => void;
  args: string;
  setArgs: (value: string) => void;
  url: string;
  setUrl: (value: string) => void;
  env: MappingEntry[];
  setEnv: (value: MappingEntry[]) => void;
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
  reuseScope,
  setReuseScope,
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
  const { t } = useI18n();
  const sensitiveTitle = valuesDirty ? t("mcp.saveEnvironmentFirst") : revealSensitive ? t("common.hide") : t("common.show");
  function updateEnvironment(id: number, field: "key" | "value", value: string) {
    setEnv(env.map((entry) => entry.id === id ? { ...entry, [field]: value } : entry));
  }

  function removeEnvironment(id: number) {
    setEnv(env.filter((entry) => entry.id !== id));
  }

  return <>
    <label>{t("mcp.serverId")}<input required pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,127}" value={serverId} onChange={(event) => setServerId(event.target.value)} disabled={selected} placeholder="filesystem" /></label>
    <label>{t("mcp.transport")}<select value={transport} onChange={(event) => setTransport(event.target.value as McpTransport)}><option value="stdio">stdio</option><option value="sse">sse</option><option value="streamable_http">streamable_http</option></select></label>
    {transport === "stdio" ? <>
      {!selected && <label>{t("mcp.commandSource")}<select value={launchMode} onChange={(event) => {
        const next = event.target.value as StdioLaunchMode;
        setLaunchMode(next);
        setCommand(next === "npx" ? "npx" : "");
      }}><option value="npx">{t("mcp.npxDemand")}</option>{!IS_WEB_MODE && <option value="npm_global">{t("mcp.npmGlobal")}</option>}<option value="custom">{t("mcp.customCommand")}</option></select></label>}
      {launchMode === "npm_global" && !selected ? <><label>{t("mcp.npmPackage")}<input required value={npmPackage} onChange={(event) => setNpmPackage(event.target.value)} placeholder="@modelcontextprotocol/server-filesystem" /><small>{t("mcp.npmPackageHint")}</small></label><label>{t("mcp.executableCommand")}<input value={command} onChange={(event) => setCommand(event.target.value)} placeholder={t("mcp.detectExecutable")} /><small>{t("mcp.executableHint")}</small></label></> : <label>{t("mcp.command")}<input required value={command} onChange={(event) => setCommand(event.target.value)} placeholder={launchMode === "npx" ? "npx" : "mcp-server-filesystem"} /></label>}
      <label>{t("mcp.arguments")}<textarea value={args} onChange={(event) => setArgs(event.target.value)} placeholder={launchMode === "npx" ? "-y\n@modelcontextprotocol/server-filesystem\nC:\\workspace" : "C:\\workspace"} /></label>
      <label>{t("mcp.reuseScope")}<select value={reuseScope} onChange={(event) => setReuseScope(event.target.value as "conversation" | "project")}><option value="conversation">{t("mcp.reuseScopeConversation")}</option><option value="project">{t("mcp.reuseScopeProject")}</option></select><small>{t("mcp.reuseScopeHint")}</small></label>
    </> : <>
      <label>{t("mcp.serverUrl")}<input required type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://example.test/mcp" /></label>
    </>}
    <section className="mcp-mapping-field" aria-labelledby="mcp-environment-label">
      <div className="mcp-field-label"><span id="mcp-environment-label">{t("mcp.environment")}</span>{canRevealSensitive && <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={sensitiveTitle} aria-label={sensitiveTitle} disabled={loadingValues || valuesDirty}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>}</div>
      <div className="mcp-mapping-head" aria-hidden="true"><span>{t("mcp.environmentVariableName")}</span><span>{t("mcp.environmentVariableValue")}</span></div>
      <div className="mcp-mapping-list">
        {env.map((entry) => <div className="mcp-mapping-row" key={entry.id}>
          <input value={entry.key} onChange={(event) => updateEnvironment(entry.id, "key", event.target.value)} placeholder={t("mcp.environmentVariableNamePlaceholder")} aria-label={t("mcp.environmentVariableName")} disabled={loadingValues} />
          <input value={entry.value} onChange={(event) => updateEnvironment(entry.id, "value", event.target.value)} placeholder={t("mcp.environmentVariableValuePlaceholder")} aria-label={t("mcp.environmentVariableValue")} disabled={loadingValues} />
          <button type="button" className="mcp-inline-icon danger" onClick={() => removeEnvironment(entry.id)} title={t("mcp.removeEnvironmentVariable")} aria-label={t("mcp.removeEnvironmentVariable")} disabled={loadingValues}><Trash2 size={15} /></button>
        </div>)}
      </div>
      <button type="button" className="mcp-add-mapping" onClick={() => setEnv([...env, createMappingEntry()])} disabled={loadingValues}><Plus size={14} />{t("mcp.addEnvironmentVariable")}</button>
      <small>{t("mcp.environmentValueHint")}</small>
    </section>
    {transport !== "stdio" && <label><span className="mcp-field-label">{t("mcp.headers")}{canRevealSensitive && <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={valuesDirty ? t("mcp.saveHeadersFirst") : revealSensitive ? t("common.hide") : t("common.show")} aria-label={valuesDirty ? t("mcp.saveHeadersFirst") : revealSensitive ? t("common.hide") : t("common.show")} disabled={loadingValues || valuesDirty}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>}</span><textarea value={headers} onChange={(event) => setHeaders(event.target.value)} placeholder="Authorization=Bearer your-token" disabled={loadingValues} /><small>{t("mcp.headersHint")}</small></label>}
    <label className="mcp-check"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> {t("mcp.enabledFuture")}</label>
    <label className="mcp-check"><input type="checkbox" checked={trusted} onChange={(event) => setTrusted(event.target.checked)} /> {t("mcp.trustedConnect")}</label>
    <label>{t("mcp.allowlist")}<textarea value={allowlist} onChange={(event) => setAllowlist(event.target.value)} placeholder="read_file" /></label>
    <label>{t("mcp.denylist")}<textarea value={denylist} onChange={(event) => setDenylist(event.target.value)} placeholder="delete_file" /></label>
  </>;
}

type McpJsonEditorProps = {
  value: string;
  exportValue: string;
  serverId: string;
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
  exportValue,
  serverId,
  onChange,
  revealSensitive,
  loading,
  dirty,
  blocked,
  onToggleSensitive,
  onSave,
  saving,
}: McpJsonEditorProps) {
  const { t } = useI18n();
  const [view, setView] = useState<"installed" | "export">("installed");
  const visibilityBlocked = dirty || blocked;
  const sensitiveTitle = visibilityBlocked ? t("mcp.saveOrDiscardFirst") : revealSensitive ? t("common.hide") : t("common.show");
  function downloadExport() {
    if (!exportValue) return;
    const file = new Blob([`${exportValue}\n`], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${serverId}-mcp.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  }
  return <section className="mcp-json-editor" aria-label={t("mcp.jsonViews")}>
    <div className="mcp-source-tabs mcp-json-tabs" role="tablist" aria-label={t("mcp.jsonViews")}>
      <button type="button" role="tab" aria-selected={view === "installed"} className={view === "installed" ? "selected" : ""} onClick={() => setView("installed")}>{t("mcp.installedJson")}</button>
      <button type="button" role="tab" aria-selected={view === "export"} className={view === "export" ? "selected" : ""} onClick={() => setView("export")}>{t("mcp.exportableJson")}</button>
    </div>
    {view === "installed" ? <>
      <div className="mcp-json-heading">
        <small>{t("mcp.jsonEditorHint")}</small>
        <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={sensitiveTitle} aria-label={sensitiveTitle} disabled={loading || visibilityBlocked}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>
      </div>
      <textarea className="mcp-json-textarea" value={value} onChange={(event) => onChange(event.target.value)} disabled={loading} spellCheck={false} aria-label={t("mcp.installedJsonAria")} />
      <div className="mcp-json-footer">
        <small>{t("mcp.maskedValuesHint")}</small>
        <button type="button" className="primary" onClick={onSave} disabled={loading || saving || !dirty || blocked}><Save size={14} />{saving ? t("mcp.savingJson") : t("mcp.saveInstalledJson")}</button>
      </div>
    </> : <>
      <div className="mcp-json-heading">
        <small>{t("mcp.exportableJsonHint")}</small>
        <button type="button" className="mcp-inline-icon" onClick={onToggleSensitive} title={sensitiveTitle} aria-label={sensitiveTitle} disabled={loading || visibilityBlocked}>{revealSensitive ? <EyeOff size={15} /> : <Eye size={15} />}</button>
      </div>
      <textarea className="mcp-json-textarea" value={exportValue} readOnly disabled={loading || !exportValue} spellCheck={false} aria-label={t("mcp.exportableJsonAria")} />
      <div className="mcp-json-footer">
        <small>{t("mcp.exportableJsonHint")}</small>
        <button type="button" className="primary" onClick={downloadExport} disabled={loading || !exportValue}><Download size={14} />{t("mcp.downloadJson")}</button>
      </div>
    </>}
  </section>;
}
