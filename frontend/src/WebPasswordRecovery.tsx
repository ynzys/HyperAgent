import { FormEvent, useState } from "react";
import { api } from "./api";
import "./WebAuthGate.css";

export function WebPasswordRecovery({ onBack }: { onBack: () => void }) {
  const [token] = useState(() => new URLSearchParams(window.location.hash.split("?")[1] || "").get("token") || "");
  const resetting = window.location.hash.startsWith("#/reset-password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (resetting && password !== confirm) { setError("两次输入的密码不一致。"); return; }
    if (resetting && !token) { setError("重置链接无效，请重新申请找回密码。"); return; }
    setBusy(true);
    try {
      const result = resetting ? await api.webAuth.confirmPasswordReset(token, password) : await api.webAuth.requestPasswordReset(email.trim());
      setMessage(result.message);
      setDone(true);
      setPassword(""); setConfirm("");
      if (resetting) window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#/reset-password`);
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }

  return <main className="web-auth-page"><section className="web-auth-panel">
    <h1>{resetting ? "重置密码" : "找回密码"}</h1>
    <p className="web-auth-subtitle">{resetting ? "设置新密码后，请重新登录。" : "输入注册邮箱，我们会向符合条件的账号发送重置链接。"}</p>
    {!done && <form onSubmit={(event) => void submit(event)}>
      {resetting ? <>
        <label>新密码<input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={password} onChange={(event) => setPassword(event.target.value)} /></label>
        <label>确认新密码<input type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={confirm} onChange={(event) => setConfirm(event.target.value)} /></label>
        <p className="web-auth-hint">请使用 12–128 个字符。</p>
      </> : <label>注册邮箱<input type="email" autoComplete="email" required maxLength={254} value={email} onChange={(event) => setEmail(event.target.value)} /></label>}
      <button className="web-auth-submit" disabled={busy} type="submit">{busy ? "处理中…" : resetting ? "重置密码" : "发送重置邮件"}</button>
    </form>}
    {message && <p className="web-auth-message" role="status">{message}</p>}
    {error && <p className="web-auth-error" role="alert">{error}</p>}
    <div className="web-auth-recovery-actions"><button className="web-auth-secondary" type="button" disabled={busy} onClick={onBack}>返回登录</button>
      {resetting && !done && <a className="settings-inline-link" href="#/forgot-password">重新申请重置链接</a>}
    </div>
  </section></main>;
}
