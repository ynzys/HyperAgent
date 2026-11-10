import { useEffect, useState } from "react";
import { Copy, Plus, Trash2 } from "lucide-react";
import { api, type WebInvitation } from "./api";

type ExpiryHours = 24 | 72 | 168 | 720;

function formatDate(value: string) {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

export function WebInvitationManagement() {
  const [items, setItems] = useState<WebInvitation[]>([]);
  const [expiresInHours, setExpiresInHours] = useState<ExpiryHours>(72);
  const [issued, setIssued] = useState<{ code: string; expires_at: string } | null>(null);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function load() {
    try {
      const result = await api.webAuth.adminInvitations();
      setItems(result.items);
      setError("");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "邀请码读取失败"); }
  }

  useEffect(() => { void load(); }, []);

  async function create() {
    setBusy(true); setError(""); setMessage("");
    try {
      const result = await api.webAuth.createInvitation(expiresInHours);
      setIssued({ code: result.code, expires_at: result.expires_at });
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "邀请码生成失败"); }
    finally { setBusy(false); }
  }

  async function remove(id: string) {
    setDeletingId(id); setError(""); setMessage("");
    try {
      await api.webAuth.deleteInvitation(id);
      setConfirmingId(null);
      setMessage("未使用的邀请码已删除。");
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "邀请码删除失败"); }
    finally { setDeletingId(null); }
  }

  async function copyCode() {
    if (!issued || !navigator.clipboard) { setError("当前浏览器不支持复制，请手动复制邀请码。"); return; }
    try {
      await navigator.clipboard.writeText(issued.code);
      setMessage("邀请码已复制。");
    } catch { setError("复制失败，请手动复制邀请码。"); }
  }

  const now = Date.now();
  return <section className="web-auth-section web-invitations" aria-labelledby="web-invitations-title">
    <h2 id="web-invitations-title">邀请码</h2>
    <p className="web-auth-hint">每个邀请码只能注册一个账号。完整邀请码仅在生成后显示一次。</p>
    <div className="web-invitation-toolbar">
      <label>有效期<select value={expiresInHours} disabled={busy} onChange={(event) => setExpiresInHours(Number(event.target.value) as ExpiryHours)}>
        <option value={24}>24 小时</option><option value={72}>3 天</option><option value={168}>7 天</option><option value={720}>30 天</option>
      </select></label>
      <button className="web-auth-submit" type="button" disabled={busy} onClick={() => void create()}><Plus size={16} />生成邀请码</button>
    </div>
    {issued && <div className="web-invitation-issued" role="status">
      <div><strong>新邀请码</strong><code>{issued.code}</code><span>有效期至 {formatDate(issued.expires_at)}</span></div>
      <div className="web-account-actions"><button type="button" className="web-auth-secondary" onClick={() => void copyCode()}><Copy size={16} />复制</button><button type="button" className="web-auth-secondary" onClick={() => setIssued(null)}>完成</button></div>
    </div>}
    {message && <p className="web-auth-message" role="status">{message}</p>}
    {error && <p className="web-auth-error" role="alert">{error}</p>}
    <div className="web-invitation-list" aria-live="polite">
      {!items.length ? <p className="web-auth-hint">还没有邀请码。</p> : items.map((item) => {
        const redeemed = Boolean(item.redeemed_at);
        const expired = new Date(item.expires_at).getTime() <= now;
        const status = redeemed ? "已使用" : expired ? "已过期" : "待使用";
        return <article className="web-invitation-row" key={item.id}>
          <div className="web-invitation-main"><code>{item.code_hint}</code><span className={redeemed ? "web-invitation-status redeemed" : expired ? "web-invitation-status expired" : "web-invitation-status pending"}>{status}</span>
            {redeemed && <span>{item.redeemed_display_name || item.redeemed_email} · {item.redeemed_email}</span>}
            <small>创建于 {formatDate(item.created_at)} · 有效期至 {formatDate(item.expires_at)}{item.redeemed_at ? ` · 使用于 ${formatDate(item.redeemed_at)}` : ""}</small>
          </div>
          {!redeemed && (confirmingId === item.id ? <div className="web-account-actions"><button className="web-auth-danger" type="button" disabled={deletingId === item.id} onClick={() => void remove(item.id)}>{deletingId === item.id ? "删除中…" : "确认删除"}</button><button className="web-auth-secondary" type="button" disabled={deletingId === item.id} onClick={() => setConfirmingId(null)}>取消</button></div> : <button className="web-invitation-delete" type="button" aria-label={`删除邀请码 ${item.code_hint}`} title="删除未使用的邀请码" onClick={() => setConfirmingId(item.id)}><Trash2 size={17} /></button>)}
        </article>;
      })}
    </div>
  </section>;
}
