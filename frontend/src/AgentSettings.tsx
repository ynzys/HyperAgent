import { useEffect, useMemo, useState } from "react";
import { FileCode2, FolderOpen, RefreshCw, Save, Trash2 } from "lucide-react";
import { api, type AgentCatalog, type AgentDescriptor, type AgentScope, type Project } from "./api";
import { type MessageKey, useI18n } from "./i18n";

function scopeTitle(scope: AgentScope, t: (key: MessageKey) => string) {
  if (scope === "distribution") return t("agents.distribution");
  if (scope === "global") return t("agents.global");
  return t("agents.project");
}

function scopeAgents(catalog: AgentCatalog | null, scope: AgentScope) {
  if (!catalog) return [];
  return scope === "distribution" ? catalog.distribution_agents : scope === "global" ? catalog.global_agents : catalog.project_agents;
}

export function AgentSettings({ project }: { project: Project | null }) {
  const { t } = useI18n();
  const [scope, setScope] = useState<AgentScope>("global");
  const [catalog, setCatalog] = useState<AgentCatalog | null>(null);
  const [selection, setSelection] = useState<AgentDescriptor | null>(null);
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const projectId = project?.id;
  const agents = useMemo(() => scopeAgents(catalog, scope), [catalog, scope]);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      setCatalog(await api.agents(projectId));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setSelection(null);
    setContent("");
    void load();
  }, [projectId]);

  async function select(agent: AgentDescriptor) {
    setSelection(agent);
    setError(null);
    try {
      setContent((await api.agent(agent.scope, agent.name, agent.scope === "project" ? projectId : undefined)).content);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  async function save() {
    if (!selection || selection.scope === "distribution") return;
    setSaving(true);
    setError(null);
    try {
      await api.saveAgent(selection.scope, selection.name, content, selection.scope === "project" ? projectId : undefined);
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!selection || selection.scope === "distribution") return;
    setSaving(true);
    try {
      await api.deleteAgent(selection.scope, selection.name, selection.scope === "project" ? projectId : undefined);
      setSelection(null);
      setContent("");
      await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return <section className="settings-page agent-settings-page">
    <header className="settings-page-header agent-settings-header">
      <div><span className="eyebrow">{t("agents.eyebrow")}</span><h1>{t("agents.title")}</h1><p>{t("agents.description")}</p></div>
      <button type="button" className="skill-icon-button" onClick={() => void load()} disabled={loading} title={t("agents.refresh")} aria-label={t("agents.refresh")}><RefreshCw size={16} /></button>
    </header>
    <div className="skill-scope-tabs" role="tablist" aria-label={t("agents.scope")}>
      {(["global", "project", "distribution"] as AgentScope[]).map((item) => <button type="button" role="tab" key={item} aria-selected={scope === item} className={scope === item ? "selected" : ""} disabled={item === "project" && !projectId} onClick={() => { setScope(item); setSelection(null); setContent(""); }}>{scopeTitle(item, t)}</button>)}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="skill-settings-layout agent-settings-layout">
      <section className="skill-catalog" aria-label={scopeTitle(scope, t)}>
        <div className="skill-catalog-heading"><span>{scopeTitle(scope, t)}</span><span>{loading ? t("common.loading") : t("agents.count", { count: agents.length })}</span></div>
        <div className="skill-list">
          {!loading && !agents.length && <p className="skill-empty">{t("agents.empty")}</p>}
          {agents.map((agent) => <button type="button" key={agent.name} className={`skill-list-item ${selection?.name === agent.name ? "selected" : ""}`} onClick={() => void select(agent)}>
            <span className="skill-list-name"><FileCode2 size={15} />{agent.name}</span>
            <span className="skill-list-meta"><span>{agent.source}</span><span>v{agent.version}</span>{agent.effective && <span>{t("agents.effective")}</span>}</span>
          </button>)}
        </div>
      </section>
      <section className="skill-detail">
        {selection ? <>
          <div className="skill-detail-heading">
            <div><span className="eyebrow">{selection.source}</span><h2>{selection.name}</h2><p>{selection.description}</p></div>
            <div className="skill-detail-actions">
              <button type="button" onClick={() => void api.openAgentDirectory(selection.scope, selection.name, selection.scope === "project" ? projectId : undefined)} title={t("agents.openFolder")} aria-label={t("agents.openFolder")}><FolderOpen size={15} /></button>
              {selection.source === "git" && <button type="button" onClick={() => void api.refreshGitAgent(selection.scope as "global" | "project", selection.name, selection.scope === "project" ? projectId : undefined).then(load).catch((reason) => setError((reason as Error).message))} title={t("agents.refreshSource")} aria-label={t("agents.refreshSource")}><RefreshCw size={15} /></button>}
              {selection.scope !== "distribution" && <button type="button" className="danger" onClick={() => void remove()} title={t("agents.delete")} aria-label={t("agents.delete")} disabled={saving}><Trash2 size={15} /></button>}
            </div>
          </div>
          <div className="skill-metadata"><span>{t("agents.version", { value: selection.version })}</span><span>{t("agents.resources", { count: selection.resource_count })}</span><span>{selection.content_hash.slice(0, 12)}</span></div>
          <label className="skill-editor-label">{t("agents.manifest")}<textarea value={content} onChange={(event) => setContent(event.target.value)} readOnly={selection.scope === "distribution"} /></label>
          {selection.scope !== "distribution" && <footer className="settings-save-footer"><button className="primary" type="button" onClick={() => void save()} disabled={saving}><Save size={15} />{t("agents.save")}</button></footer>}
        </> : <div className="skill-empty">{t("agents.select")}</div>}
      </section>
    </div>
  </section>;
}
