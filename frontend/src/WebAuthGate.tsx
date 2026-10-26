import { FormEvent, useEffect, useState } from "react";
import { api, type WebAccount, type WebSmtpSettings } from "./api";
import "./WebAuthGate.css";

type AuthMode = "login" | "register" | "verify";

function verificationTokenFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash;
  const separator = hash.indexOf("?");
  if (!hash.startsWith("#/verify-email") || separator < 0) return null;
  const token = new URLSearchParams(hash.slice(separator + 1)).get("token")?.trim();
  return token || null;
}

export function WebAuthGate() {
  const [verificationToken] = useState(verificationTokenFromLocation);
  const [mode, setMode] = useState<AuthMode>(() => verificationTokenFromLocation() ? "verify" : "login");
  const [login, setLogin] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [account, setAccount] = useState<WebAccount | null>(null);
  const [smtp, setSmtp] = useState<WebSmtpSettings>({ host: "", port: 465, tls: "implicit", from_address: "", username: "", password_configured: false });
  const [smtpPassword, setSmtpPassword] = useState("");
  const [smtpBusy, setSmtpBusy] = useState(false);
  const [smtpMessage, setSmtpMessage] = useState<string | null>(null);
  const [smtpMessageKind, setSmtpMessageKind] = useState<"success" | "error">("success");
  const [passwordVisible, setPasswordVisible] = useState(false);

  useEffect(() => {
    let active = true;
    if (verificationToken) {
      void api.webAuth.verifyEmail(verificationToken).then(({ message }) => {
        if (!active) return;
        setMessage(message || "邮箱验证成功，请登录。");
        setMode("login");
        window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
      }).catch((requestError) => {
        if (!active) return;
        setError(requestError instanceof Error ? requestError.message : "邮箱验证失败");
        setMode("login");
      }).finally(() => {
        if (active) setBusy(false);
      });
      return () => { active = false; };
    }
    void api.webAuth.me().then(({ account }) => {
      if (active) setAccount(account);
    }).catch((requestError) => {
      if (!active) return;
      if (requestError instanceof DOMException && requestError.name === "AbortError") {
        setError("登录状态检查超时，请确认 Web Runtime 正在运行后重试。");
      }
    }).finally(() => {
      if (active) setBusy(false);
    });
    return () => { active = false; };
  }, [verificationToken]);

  useEffect(() => {
    if (!account || account.role !== "admin") return;
    void api.webAuth.smtpSettings().then(setSmtp).catch((requestError) => { setSmtpMessageKind("error"); setSmtpMessage(requestError instanceof Error ? requestError.message : "邮件配置读取失败"); });
  }, [account]);

  async function logout() {
    setBusy(true);
    try {
      await api.webAuth.logout();
      setAccount(null);
      setMessage(null);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Logout failed");
    } finally {
      setBusy(false);
    }
  }

  async function saveSmtp() {
    setSmtpBusy(true);
    setSmtpMessage(null);
    try {
      const saved = await api.webAuth.saveSmtpSettings({
        host: smtp.host,
        port: smtp.port,
        tls: smtp.tls,
        from_address: smtp.from_address,
        username: smtp.username,
        password: smtpPassword,
      });
      setSmtp(saved);
      setSmtpPassword("");
      setSmtpMessageKind("success");
      setSmtpMessage("SMTP 配置已保存，下一次注册时会使用新配置。");
    } catch (requestError) {
      setSmtpMessageKind("error");
      setSmtpMessage(requestError instanceof Error ? requestError.message : "SMTP 配置保存失败");
    } finally {
      setSmtpBusy(false);
    }
  }

  async function testSmtp() {
    setSmtpBusy(true);
    setSmtpMessage(null);
    try {
      await api.webAuth.testSmtpSettings();
      setSmtpMessageKind("success");
      setSmtpMessage("连接成功，SMTP 主机、端口、TLS 和授权码可用。");
    } catch (requestError) {
      setSmtpMessageKind("error");
      setSmtpMessage(requestError instanceof Error ? requestError.message : "SMTP 连接测试失败");
    } finally {
      setSmtpBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setMessage(null);
    if (mode === "register" && password !== passwordConfirm) {
      setError("两次输入的密码不一致，请重新输入。");
      return;
    }
    setBusy(true);
    try {
      if (mode === "register") {
        const result = await api.webAuth.register({ login, email, display_name: displayName, password, password_confirm: passwordConfirm });
        setMessage(result.message || "Registration submitted. Check your email to verify the account.");
        setMode("login");
        setPassword("");
        setPasswordConfirm("");
      } else {
        const result = await api.webAuth.login(login, password);
        setAccount(result.account);
      }
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  if (busy && !error && !message) return <main className="web-auth-page"><div className="web-auth-panel"><p>{mode === "verify" ? "正在验证邮箱…" : "正在检查登录状态…"}</p></div></main>;

  if (account) return <main className="web-auth-page"><section className="web-auth-panel" aria-labelledby="web-auth-title"><h1 id="web-auth-title">HydroAgent Web</h1><p className="web-auth-subtitle">已登录：{account.display_name}</p>{account.role === "admin" && <div className="web-auth-smtp"><h2>邮件服务（SMTP）</h2><p className="web-auth-hint">配置后，注册验证邮件会通过该服务发送。密码只写入服务端 .env，不会回显。</p><label>SMTP 主机<input value={smtp.host} onChange={(event) => setSmtp({ ...smtp, host: event.target.value })} placeholder="smtp.163.com" /></label><label>端口<input type="number" min={1} max={65535} value={smtp.port} onChange={(event) => setSmtp({ ...smtp, port: Number(event.target.value) })} /></label><label>TLS 模式<select value={smtp.tls} onChange={(event) => setSmtp({ ...smtp, tls: event.target.value as WebSmtpSettings["tls"] })}><option value="implicit">Implicit TLS</option><option value="starttls">STARTTLS</option><option value="none">无</option></select></label><label>发件人邮箱<input type="email" value={smtp.from_address} onChange={(event) => setSmtp({ ...smtp, from_address: event.target.value })} placeholder="yourname@163.com" /></label><label>SMTP 用户名<input value={smtp.username} onChange={(event) => setSmtp({ ...smtp, username: event.target.value })} /></label><label>SMTP 授权码{smtp.password_configured && <span className="web-auth-hint">（已配置，留空保持不变）</span>}<input type="password" value={smtpPassword} onChange={(event) => setSmtpPassword(event.target.value)} autoComplete="new-password" /></label>{smtpMessage && <p className={smtpMessageKind === "error" ? "web-auth-error" : "web-auth-message"} role={smtpMessageKind === "error" ? "alert" : "status"}>{smtpMessage}</p>}<div className="web-auth-actions"><button className="web-auth-submit" type="button" onClick={() => void saveSmtp()} disabled={smtpBusy}>{smtpBusy ? "处理中…" : "保存 SMTP 配置"}</button><button className="web-auth-secondary" type="button" onClick={() => void testSmtp()} disabled={smtpBusy}>测试连接</button></div></div>}<p className="web-auth-message">账号认证已完成。Web 工作区接口正在接入中，当前不会加载桌面本地项目数据。</p><button className="web-auth-submit" type="button" onClick={() => void logout()} disabled={busy}>退出登录</button></section></main>;

  return (
    <main className="web-auth-page">
      <section className="web-auth-panel" aria-labelledby="web-auth-title">
        <h1 id="web-auth-title">HydroAgent Web</h1>
        <p className="web-auth-subtitle">{mode === "login" ? "登录管理空间" : "创建管理空间账号"}</p>
        <div className="web-auth-tabs" role="tablist" aria-label="认证方式">
          <button type="button" className={mode === "login" ? "selected" : ""} onClick={() => { setMode("login"); setError(null); setMessage(null); setPasswordConfirm(""); }} aria-selected={mode === "login"}>登录</button>
          <button type="button" className={mode === "register" ? "selected" : ""} onClick={() => { setMode("register"); setError(null); setMessage(null); }} aria-selected={mode === "register"}>注册</button>
        </div>
        <form onSubmit={(event) => void submit(event)}>
          <label>登录名<input value={login} onChange={(event) => setLogin(event.target.value)} autoComplete="username" required maxLength={64} /></label>
          {mode === "register" && <>
            <label>邮箱<input type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" required maxLength={254} /></label>
            <label>显示名称<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} autoComplete="name" required maxLength={120} /></label>
          </>}
          <label>密码<div className="web-auth-password-field"><input type={passwordVisible ? "text" : "password"} value={password} onChange={(event) => setPassword(event.target.value)} autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={mode === "login" ? 1 : 12} maxLength={128} /><button type="button" className="web-auth-password-toggle" onClick={() => setPasswordVisible((visible) => !visible)} aria-label={passwordVisible ? "隐藏密码" : "显示密码"} aria-pressed={passwordVisible}>{passwordVisible ? "隐藏" : "显示"}</button></div>{mode === "register" && <span className="web-auth-hint">请使用 12–128 个字符；密码以密文显示，不会只允许一个字符。</span>}</label>
          {mode === "register" && <label>确认密码<div className="web-auth-password-field"><input type={passwordVisible ? "text" : "password"} value={passwordConfirm} onChange={(event) => setPasswordConfirm(event.target.value)} autoComplete="new-password" required minLength={12} maxLength={128} aria-invalid={passwordConfirm.length > 0 && password !== passwordConfirm} /></div>{passwordConfirm.length > 0 && password !== passwordConfirm && <span className="web-auth-error">两次输入的密码不一致。</span>}</label>}
          {message && <p className="web-auth-message" role="status">{message}</p>}
          {error && <p className="web-auth-error" role="alert">{error}</p>}
          <button className="web-auth-submit" type="submit" disabled={busy}>{busy ? "处理中…" : mode === "login" ? "登录" : "提交注册"}</button>
        </form>
        {mode === "register" && <p className="web-auth-hint">注册后请通过邮件验证账号，再登录管理空间。</p>}
      </section>
    </main>
  );
}
