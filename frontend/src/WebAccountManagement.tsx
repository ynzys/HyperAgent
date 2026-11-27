import { FormEvent, useEffect, useState } from "react";
import { api, type WebAccount, type WebManagedProject } from "./api";
import { WebInvitationManagement } from "./WebInvitationManagement";
import "./WebAuthGate.css";

const statusLabel = (account: WebAccount) => account.status === "pending_email" ? "待邮箱验证" : account.status === "active" ? "正常" : account.status === "disabled" ? "已停用" : "删除处理中";
const accountLabel = (account: WebAccount) => `${account.display_name || account.login}（${account.login}）`;

export function WebAccountManagement({ actorId, selectedAccountId, onSelectedAccountChange, onChanged, embeddedInSettingsPage = false }: { actorId: string; selectedAccountId?: string; onSelectedAccountChange?: (id: string) => void; onChanged: () => Promise<void>; embeddedInSettingsPage?: boolean }) {
  const [accounts, setAccounts] = useState<WebAccount[]>([]);
  const [internalSelectedId, setInternalSelectedId] = useState("");
  const [accountSearch, setAccountSearch] = useState("");
  const [projects, setProjects] = useState<WebManagedProject[]>([]);
  const [projectId, setProjectId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [pendingStatus, setPendingStatus] = useState<WebAccount["status"] | null>(null);
  const [transferConfirm, setTransferConfirm] = useState(false);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const activeSelectedId = selectedAccountId ?? internalSelectedId;
  const normalizedAccountSearch = accountSearch.trim().toLowerCase();
  const matchingAccounts = normalizedAccountSearch
    ? accounts.filter((item) => [item.display_name, item.login, item.email].some((value) => value.toLowerCase().includes(normalizedAccountSearch)))
    : [];
  const selectedAccountOption = accounts.find((item) => item.id === activeSelectedId);
  const visibleAccounts = selectedAccountOption && !matchingAccounts.some((item) => item.id === selectedAccountOption.id)
    ? [selectedAccountOption, ...matchingAccounts]
    : matchingAccounts;
  const selected = accounts.find((item) => item.id === activeSelectedId);
  const project = projects.find((item) => item.id === projectId);
  const target = accounts.find((item) => item.id === targetId);

  useEffect(() => {
    let active = true;
    void api.webAuth.adminAccounts().then(({ items }) => {
      if (!active) return;
      setAccounts(items);
      const nextId = items.some((item) => item.id === activeSelectedId) ? activeSelectedId : items.find((item) => item.status !== "deleting")?.id || items[0]?.id || "";
      if (selectedAccountId !== undefined) onSelectedAccountChange?.(nextId);
      else setInternalSelectedId(nextId);
    }).catch((reason: Error) => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [revision]);

  useEffect(() => {
    let active = true;
    setProjects([]); setProjectId(""); setTargetId(""); setLoading(true);
    if (!activeSelectedId) { setLoading(false); return; }
    void api.webAuth.accountProjects(activeSelectedId).then(({ items }) => {
      if (active) { setProjects(items); setProjectId(items[0]?.id || ""); }
    }).catch((reason: Error) => { if (active) setError(reason.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [activeSelectedId, revision]);

  function selectAccount(id: string) {
    if (selectedAccountId === undefined) setInternalSelectedId(id);
    onSelectedAccountChange?.(id); setPendingStatus(null); setTransferConfirm(false); setPassword(""); setError(""); setMessage("");
  }

  async function changeStatus(event: FormEvent) {
    event.preventDefault();
    if (!selected || !pendingStatus) return;
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api.webAuth.setAccountStatus(selected.id, pendingStatus, pendingStatus === "deleting" ? password : undefined);
      setAccounts((items) => items.map((item) => item.id === result.account.id ? result.account : item));
      setPendingStatus(null); setPassword("");
      setMessage(result.cleanup ? "账号已进入删除流程，数据将在后台清理。" : pendingStatus === "disabled" ? "账号已停用，已有登录和 API Key 已撤销。" : "账号已恢复，请重新登录并按需创建 API Key。");
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }

  async function transfer(event: FormEvent) {
    event.preventDefault();
    if (!project || !target || target.status !== "active" || target.id === activeSelectedId) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api.webAuth.transferProjectOwner(project.id, target.id);
      window.dispatchEvent(new CustomEvent("hydroagent:external-project-visibility-change", { detail: { visible: false } }));
      setTransferConfirm(false); setRevision((value) => value + 1);
      setMessage(`项目“${project.display_name}”已转移给 ${accountLabel(target)}。`);
      try { await onChanged(); } catch { setError("归属已转移，请刷新工作区以更新项目列表。"); }
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }

  return <section className={`${embeddedInSettingsPage ? "" : "settings-page "}web-auth-embedded web-account-management`}>
    <header className="settings-page-header"><div><span className="eyebrow">管理员</span><h1>用户管理</h1><p>管理账号状态、项目归属与服务授权。</p></div></header>
    <section className="web-auth-section">
      <h2>账号状态</h2>
      <label className="web-account-search">筛选账号<input type="search" value={accountSearch} onChange={(event) => setAccountSearch(event.target.value)} placeholder="按姓名、登录名或邮箱搜索" disabled={busy} /></label>
      <label>选择账号<select value={activeSelectedId} disabled={busy} onChange={(event) => selectAccount(event.target.value)}><option value="" disabled>请选择账号</option>{visibleAccounts.map((item) => <option key={item.id} value={item.id}>{item.id === activeSelectedId ? "当前选择 · " : ""}{accountLabel(item)} · {statusLabel(item)}</option>)}</select></label>
      {normalizedAccountSearch && <p className="web-auth-hint" role="status">{matchingAccounts.length ? `匹配到 ${matchingAccounts.length} 个账号` : "没有匹配的账号"}</p>}
      {selected && <>
        <p className="web-auth-hint">{selected.role === "admin" ? "管理员" : "普通用户"} · {statusLabel(selected)} · {selected.email}</p>
        {selected.id === actorId && <p className="web-auth-hint">当前登录账号不能在此停用或删除。</p>}
        <div className="web-account-actions">
          <button className="web-auth-secondary" type="button" disabled={busy || selected.id === actorId || selected.status === "deleting" || selected.status === "pending_email"} onClick={() => { setPendingStatus(selected.status === "active" ? "disabled" : "active"); setPassword(""); setError(""); }}>{selected.status === "disabled" ? "恢复账号" : "停用账号"}</button>
          <button className="web-auth-danger" type="button" disabled={busy || selected.id === actorId || selected.status === "deleting"} onClick={() => { setPendingStatus("deleting"); setPassword(""); setError(""); }}>删除账号</button>
        </div>
        {pendingStatus && <form className="web-account-confirm" onSubmit={(event) => void changeStatus(event)}>
          <p>{pendingStatus === "deleting" ? `确认删除 ${accountLabel(selected)}？该操作不可恢复。请先转移需要保留的项目；未转移的数据将被清理。` : pendingStatus === "disabled" ? `确认停用 ${accountLabel(selected)}？已有登录和 API Key 将被撤销。` : `确认恢复 ${accountLabel(selected)}？旧登录和 API Key 不会恢复。`}</p>
          {pendingStatus === "deleting" && <label>管理员当前密码<input type="password" autoComplete="current-password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>}
          <div className="web-account-actions"><button className={pendingStatus === "deleting" ? "web-auth-danger" : "web-auth-submit"} type="submit" disabled={busy || (pendingStatus === "deleting" && !password)}>{busy ? "处理中…" : "确认操作"}</button><button className="web-auth-secondary" type="button" disabled={busy} onClick={() => { setPendingStatus(null); setPassword(""); }}>取消</button></div>
        </form>}
      </>}
    </section>
    <section className="web-auth-section">
      <h2>项目归属</h2>
      <p className="web-auth-hint">项目、会话和文件将一并归属目标账号，原账号会立即失去访问权。目标账号仍受自己的服务授权限制。</p>
      {loading ? <p role="status">正在读取项目…</p> : !projects.length ? <p className="web-auth-hint">该账号没有项目。</p> : <>
        <div className="web-account-fields"><label>项目<select value={projectId} disabled={busy} onChange={(event) => { setProjectId(event.target.value); setTransferConfirm(false); }}>{projects.map((item) => <option key={item.id} value={item.id}>{item.display_name}{item.removed ? "（已移除）" : item.archived ? "（已归档）" : ""}</option>)}</select></label>
          <label>转移到<select value={targetId} disabled={busy} onChange={(event) => { setTargetId(event.target.value); setTransferConfirm(false); }}><option value="">请选择目标账号</option>{accounts.filter((item) => item.status === "active" && item.id !== activeSelectedId).map((item) => <option key={item.id} value={item.id}>{accountLabel(item)}</option>)}</select></label></div>
        <div className="web-account-actions"><button className="web-auth-secondary" type="button" disabled={busy || !project || !targetId} onClick={() => { setTransferConfirm(true); setError(""); }}>转移项目</button></div>
        {transferConfirm && project && target && <form className="web-account-confirm" onSubmit={(event) => void transfer(event)}><p>确认将“{project.display_name}”从 {selected ? accountLabel(selected) : ""} 转移给 {accountLabel(target)}？</p><div className="web-account-actions"><button type="submit" className="web-auth-submit" disabled={busy}>{busy ? "转移中…" : "确认转移"}</button><button type="button" className="web-auth-secondary" disabled={busy} onClick={() => setTransferConfirm(false)}>取消</button></div></form>}
      </>}
    </section>
    <WebInvitationManagement />
    {message && <p role="status" className="web-auth-message">{message}</p>}
    {error && <p role="alert" className="web-auth-error">{error}</p>}
  </section>;
}
