import { useEffect, useRef, useState } from "react";
import { Check, Copy, Eye, EyeOff, KeyRound, Plus, RefreshCw, ShieldAlert, ShieldCheck, ShieldOff, Trash2 } from "lucide-react";
import { api, type AgentServiceApp } from "./api";
import { ConfirmDialog } from "./DeleteDialog";
import "./SkillSettings.css";

function statusLabel(status: AgentServiceApp["status"]) {
  if (status === "active") return "已授权";
  if (status === "revoked") return "已撤销";
  return "待授权";
}

function displayedCredentialPrefix(app: AgentServiceApp): string | null {
  const prefix = app.credential_prefix;
  if (!prefix) return null;
  const expectedStart = `ha1.${app.id}.`;
  if (prefix.startsWith(expectedStart)) return prefix;
  // Older builds concatenated the first ten key characters with the secret,
  // dropping the rest of the app ID. Restore the visible prefix from its ID.
  return `${expectedStart}${prefix.slice(10)}`;
}

export function AgentServiceAppSettings() {
  const [apps, setApps] = useState<AgentServiceApp[]>([]);
  const [name, setName] = useState("");
  const [issuedKey, setIssuedKey] = useState<{ app: AgentServiceApp; api_key: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [keyVisible, setKeyVisible] = useState(true);
  const [loading, setLoading] = useState(true);
  const [showExternalProjects, setShowExternalProjects] = useState(false);
  const [visibilitySaving, setVisibilitySaving] = useState(false);
  const [busyId, setBusyId] = useState("");
  const [error, setError] = useState("");
  const [confirmation, setConfirmation] = useState<{ app: AgentServiceApp; action: "delete" | "revoke" } | null>(null);
  const keyInput = useRef<HTMLTextAreaElement>(null);

  async function reload() {
    setLoading(true);
    try {
      const [result, visibility] = await Promise.all([api.agentServiceApps(), api.agentServiceProjectVisibility()]);
      setApps(result.items);
      setShowExternalProjects(visibility.show_projects);
      setError("");
    } catch (reason) {
      setError((reason as Error).message || "无法读取接入应用");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void reload(); }, []);

  async function saveProjectVisibility(visible: boolean) {
    if (visibilitySaving) return;
    setVisibilitySaving(true);
    setError("");
    try {
      const result = await api.saveAgentServiceProjectVisibility(visible);
      setShowExternalProjects(result.show_projects);
      window.dispatchEvent(new CustomEvent("hydroagent:external-project-visibility-change", { detail: { visible: result.show_projects } }));
    } catch (reason) {
      setError((reason as Error).message || "保存工程显示设置失败");
    } finally {
      setVisibilitySaving(false);
    }
  }

  async function issue(id: string) {
    setBusyId(id);
    setError("");
    try {
      const result = await api.rotateAgentServiceAppKey(id);
      setIssuedKey(result);
      setKeyVisible(true);
      setCopied(false);
      await reload();
    } catch (reason) {
      setError((reason as Error).message || "签发密钥失败");
    } finally {
      setBusyId("");
    }
  }

  async function savePermissions(app: AgentServiceApp, enabled: boolean) {
    setBusyId(app.id);
    setError("");
    try {
      const result = await api.saveAgentServiceAppPermissions(app.id, enabled);
      setApps(current => current.map(item => item.id === app.id ? result.app : item));
    } catch (reason) {
      setError((reason as Error).message || "保存应用权限失败");
    } finally {
      setBusyId("");
    }
  }

  async function create() {
    const appName = name.trim();
    if (!appName || busyId) return;
    setBusyId("new");
    setError("");
    try {
      const result = await api.createAgentServiceApp(appName);
      setIssuedKey(result);
      setKeyVisible(true);
      setCopied(false);
      setName("");
      await reload();
    } catch (reason) {
      setError((reason as Error).message || "注册应用失败");
    } finally {
      setBusyId("");
    }
  }

  async function revoke(app: AgentServiceApp) {
    if (busyId) return;
    setBusyId(app.id);
    setError("");
    try {
      await api.revokeAgentServiceAppKey(app.id);
      if (issuedKey?.app.id === app.id) setIssuedKey(null);
      await reload();
    } catch (reason) {
      setError((reason as Error).message || "撤销密钥失败");
    } finally {
      setBusyId("");
      setConfirmation(null);
    }
  }

  async function remove(app: AgentServiceApp) {
    if (busyId) return;
    setBusyId(app.id);
    setError("");
    try {
      await api.deleteAgentServiceApp(app.id);
      if (issuedKey?.app.id === app.id) setIssuedKey(null);
      await reload();
    } catch (reason) {
      setError((reason as Error).message || "删除应用失败");
    } finally {
      setBusyId("");
      setConfirmation(null);
    }
  }

  async function copyKey() {
    if (!issuedKey) return;
    try {
      let copiedToClipboard = false;
      if (window.isSecureContext && navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(issuedKey.api_key);
          copiedToClipboard = true;
        } catch {
          // Some browsers deny clipboard permission even in secure contexts.
        }
      }
      if (!copiedToClipboard) {
        const previous = document.activeElement;
        const temporary = document.createElement("textarea");
        temporary.value = issuedKey.api_key;
        temporary.style.position = "fixed";
        temporary.style.opacity = "0";
        document.body.appendChild(temporary);
        try {
          temporary.focus();
          temporary.select();
          if (!document.execCommand("copy")) throw new Error("clipboard fallback failed");
        } finally {
          temporary.remove();
          if (previous instanceof HTMLElement) previous.focus();
        }
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      keyInput.current?.focus();
      keyInput.current?.select();
      setError(keyVisible ? "自动复制不可用，密钥已选中，请按 Ctrl+C 复制" : "自动复制不可用，请先显示密钥，再手动选择并复制");
    }
  }

  return <section className="settings-page agent-service-settings">
    <header className="settings-page-header agent-settings-header"><div><span className="eyebrow">WEB ADMINISTRATION</span><h1>应用接入</h1><p>登记外部应用并单独授权。每个应用只能访问由自己的密钥创建或归属的 Agent 会话。</p></div><button type="button" className="skill-icon-button" onClick={() => void reload()} disabled={loading} title="刷新应用列表" aria-label="刷新应用列表"><RefreshCw size={16} className={loading ? "spin" : ""} /></button></header>
    <div className="agent-service-notice"><ShieldAlert size={18} /><p>密钥仅在签发或轮换时显示一次，请保存到服务端环境变量，勿放入浏览器或代码仓库。</p></div>
    {error && <div className="form-error" role="alert">{error}</div>}
    <section className="appearance-section web-settings-section" aria-labelledby="agent-service-project-visibility-heading"><div className="web-default-row"><div><h2 id="agent-service-project-visibility-heading">工程树显示外接应用</h2><p className="web-settings-section-description">开启后，HydroAgent 管理端的工程树会显示外接应用创建的工程和会话，并可在此管理；关闭后仅隐藏它们，外接应用数据和授权保持不变。</p></div><button type="button" className={`settings-toggle${showExternalProjects ? " enabled" : ""}`} role="switch" aria-checked={showExternalProjects} aria-label="工程树显示外接应用" onClick={() => void saveProjectVisibility(!showExternalProjects)} disabled={loading || visibilitySaving}><span /></button></div></section>
    <section className="appearance-section agent-service-create"><div><h2>注册新应用</h2><p>只需输入接入方的显示名称。应用 ID 由系统自动生成，并立即签发独立密钥、完成授权。</p></div><div className="agent-service-create-row"><input aria-label="应用显示名称" value={name} onChange={(event) => setName(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void create(); }} placeholder="例如：我的 Web 应用" maxLength={120} /><button type="button" className="primary" onClick={() => void create()} disabled={!name.trim() || Boolean(busyId)}><Plus size={16} />注册并授权</button></div></section>
    <section className="agent-service-app-list"><div className="agent-service-list-heading"><h2>已登记应用</h2><span>{apps.length}</span></div>{loading && apps.length === 0 ? <p className="agent-service-empty">正在读取应用…</p> : apps.length === 0 ? <p className="agent-service-empty">尚无接入应用。</p> : apps.map((app) => { const prefix = displayedCredentialPrefix(app); return <article className="agent-service-app" key={app.id}><div className="agent-service-app-main"><span className={`agent-service-status ${app.status}`}>{app.status === "active" ? <ShieldCheck size={14} /> : app.status === "revoked" ? <ShieldOff size={14} /> : <KeyRound size={14} />}{statusLabel(app.status)}</span><h3>{app.name}</h3><small>应用 ID：<code>{app.id}</code></small>{prefix && <small>密钥标识（仅用于识别）：<code>{prefix}</code></small>}{app.last_used_at && <small>最近调用：{new Date(app.last_used_at).toLocaleString()}</small>}<div className="web-default-row"><div><strong>管理本应用助手配置</strong><small>允许此密钥更新专属 MCP 和助手配置，并运行声明的工具。</small></div><button type="button" className={`settings-toggle${app.manage_integration ? " enabled" : ""}`} role="switch" aria-checked={Boolean(app.manage_integration)} aria-label={`管理本应用助手配置：${app.name}`} onClick={() => void savePermissions(app, !app.manage_integration)} disabled={Boolean(busyId)}><span /></button></div></div><div className="agent-service-app-actions"><button type="button" onClick={() => void issue(app.id)} disabled={Boolean(busyId)}>{busyId === app.id ? "处理中…" : app.status === "active" ? "轮换并显示完整密钥" : "签发并显示完整密钥"}</button>{app.status === "active" && <button type="button" className="danger-text" onClick={() => setConfirmation({ app, action: "revoke" })} disabled={Boolean(busyId)}>撤销</button>}<button type="button" className="danger-text" onClick={() => setConfirmation({ app, action: "delete" })} disabled={Boolean(busyId)}><Trash2 size={15} />删除</button></div>{issuedKey?.app.id === app.id && <div className="agent-service-inline-issued" aria-live="polite"><strong>本次签发的完整密钥</strong><p>轮换已立即生效，旧密钥已经失效。关闭后无法再次显示完整密钥，也不能恢复旧密钥。</p><div className="agent-service-key-row"><div className="agent-service-key-control"><textarea aria-label="新签发的应用密钥" ref={keyInput} readOnly rows={1} value={keyVisible ? issuedKey.api_key : "•".repeat(issuedKey.api_key.length)} onFocus={(event) => event.currentTarget.select()} /><button type="button" aria-label={keyVisible ? "隐藏密钥" : "显示密钥"} title={keyVisible ? "隐藏密钥" : "显示密钥"} onMouseDown={(event) => event.preventDefault()} onClick={() => setKeyVisible((visible) => !visible)}>{keyVisible ? <EyeOff size={16} /> : <Eye size={16} />}</button><button type="button" aria-label={copied ? "已复制" : "复制密钥"} title={copied ? "已复制" : "复制密钥"} onMouseDown={(event) => event.preventDefault()} onClick={() => void copyKey()}>{copied ? <Check size={16} /> : <Copy size={16} />}</button></div><button type="button" onClick={() => setIssuedKey(null)}>关闭</button></div><small>将此密钥保存到接入应用的服务端环境变量中；请求时通过 <code>X-HydroAgent-App-Key</code> 发送。</small></div>}</article>; })}</section>
    {confirmation && <ConfirmDialog
      title={confirmation.action === "delete" ? "删除接入应用" : "撤销应用密钥"}
      description={confirmation.action === "delete"
        ? `删除“${confirmation.app.name}”？该应用的密钥会立即失效，应用将从列表移除；已有历史会话会保留。`
        : `撤销“${confirmation.app.name}”的访问密钥？该应用的后续请求会立即失败。`}
      confirmLabel={confirmation.action === "delete" ? "确认删除" : "确认撤销"}
      confirming={Boolean(busyId)}
      onCancel={() => { if (!busyId) setConfirmation(null); }}
      onConfirm={() => { void (confirmation.action === "delete" ? remove(confirmation.app) : revoke(confirmation.app)); }}
    />}
  </section>;
}
