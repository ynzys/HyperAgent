import { FormEvent, useEffect, useRef, useState } from "react";
import { Copy, Eye, EyeOff, LogOut } from "lucide-react";
import { api, type Profile, type WebAccessKey, type WebAccount, type WebGrant, type WebPermissionRequest, type WebPermissions, type WebServiceGrantApproval, type WebSmtpSettings } from "./api";
import { useI18n } from "./i18n";
import "./WebAuthGate.css";

type AuthMode = "login" | "register" | "verify" | "mfa";
type ServiceGrantDraft = WebServiceGrantApproval;

type ModelAuthorizationOption = { id: string; scope: string; profileId: string; profileName: string; provider: Profile["provider"] };
const ACCESS_KEY_SCOPES = [
  ["catalog:read", "读取模型与服务目录"],
  ["sessions:read", "读取会话"],
  ["sessions:create", "创建会话"],
  ["sessions:update", "更新会话"],
  ["sessions:delete", "删除会话"],
  ["runs:create", "发起运行"],
  ["runs:read", "读取运行结果"],
  ["runs:cancel", "取消运行"],
  ["approvals:decide", "处理运行审批"],
  ["attachments:read", "读取附件"],
  ["attachments:write", "上传附件"],
  ["workspace:write", "写入工作区"],
  ["agent-service:sync", "同步 Agent、模型范围与 MCP"],
] as const;

function providerLabel(provider: Profile["provider"]): string {
  if (provider === "anthropic") return "Anthropic";
  if (provider === "google_genai") return "Google Gemini";
  return "OpenAI 兼容";
}

function modelScopeKey(profileId: string, modelId: string): string {
  return `profile:v1:${encodeURIComponent(profileId)}:${encodeURIComponent(modelId)}`;
}

function modelAuthorizationGroups(options: ModelAuthorizationOption[]): Array<{ key: string; title: string; options: ModelAuthorizationOption[] }> {
  const groups = new Map<string, { key: string; title: string; options: ModelAuthorizationOption[] }>();
  options.forEach((option) => {
    const key = `${option.provider}:${option.profileId}`;
    const group = groups.get(key) || { key, title: `${providerLabel(option.provider)} · ${option.profileName}`, options: [] };
    group.options.push(option);
    groups.set(key, group);
  });
  return [...groups.values()];
}

function verificationTokenFromLocation(): string | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash;
  const separator = hash.indexOf("?");
  if (!hash.startsWith("#/verify-email") || separator < 0) return null;
  const token = new URLSearchParams(hash.slice(separator + 1)).get("token")?.trim();
  return token || null;
}

export function WebAuthGate({ onAuthenticated, onEnterWorkspace, embedded = false, embeddedAccount = null, accessKeysOnly = false, passwordOnly = false, authorizationOnly = false, configManagementOnly = false, selectedManagedAccountId, hideEmbeddedHeader = false }: { onAuthenticated?: (account: WebAccount | null) => void; onEnterWorkspace?: () => void; embedded?: boolean; embeddedAccount?: WebAccount | null; accessKeysOnly?: boolean; passwordOnly?: boolean; authorizationOnly?: boolean; configManagementOnly?: boolean; selectedManagedAccountId?: string; hideEmbeddedHeader?: boolean }) {
  const { t } = useI18n();
  const [verificationToken] = useState(verificationTokenFromLocation);
  const verificationRequestRef = useRef<ReturnType<typeof api.webAuth.verifyEmail> | null>(null);
  const [mode, setMode] = useState<AuthMode>(() => verificationTokenFromLocation() ? "verify" : "login");
  const [login, setLogin] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [password, setPassword] = useState("");
  const [passwordConfirm, setPasswordConfirm] = useState("");
  const [mfaChallenge, setMfaChallenge] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [account, setAccount] = useState<WebAccount | null>(embeddedAccount);
  const [smtp, setSmtp] = useState<WebSmtpSettings>({ host: "", port: 465, tls: "implicit", from_address: "", username: "", password: "", password_configured: false });
  const [smtpPassword, setSmtpPassword] = useState("");
  const [smtpPasswordVisible, setSmtpPasswordVisible] = useState(false);
  const [smtpBusy, setSmtpBusy] = useState(false);
  const [smtpMessage, setSmtpMessage] = useState<string | null>(null);
  const [smtpMessageKind, setSmtpMessageKind] = useState<"success" | "error">("success");
  const [mfaEnabled, setMfaEnabled] = useState(false);
  const [mfaEnrollment, setMfaEnrollment] = useState<{ secret: string; recovery_codes: string[]; otpauth_uri: string } | null>(null);
  const [mfaPassword, setMfaPassword] = useState("");
  const [mfaActionCode, setMfaActionCode] = useState("");
  const [mfaBusy, setMfaBusy] = useState(false);
  const [mfaMessage, setMfaMessage] = useState<string | null>(null);
  const [mfaError, setMfaError] = useState<string | null>(null);
  const [passwordVisible, setPasswordVisible] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newPasswordConfirm, setNewPasswordConfirm] = useState("");
  const [passwordChangeError, setPasswordChangeError] = useState<string | null>(null);
  const [passwordChangeBusy, setPasswordChangeBusy] = useState(false);
  const [permissions, setPermissions] = useState<WebPermissions | null>(null);
  const [projectNames, setProjectNames] = useState<Record<string, string>>({});
  const [permissionMessage, setPermissionMessage] = useState<string | null>(null);
  const [permissionBusy, setPermissionBusy] = useState(false);
  const [defaultModelDraft, setDefaultModelDraft] = useState("");
  const [defaultModelMessage, setDefaultModelMessage] = useState<string | null>(null);
  const [defaultModelError, setDefaultModelError] = useState<string | null>(null);
  const [defaultModelBusy, setDefaultModelBusy] = useState(false);
  const [accessKeys, setAccessKeys] = useState<WebAccessKey[]>([]);
  const [accessKeyName, setAccessKeyName] = useState("");
  const [accessKeyPassword, setAccessKeyPassword] = useState("");
  const [accessKeyScopes, setAccessKeyScopes] = useState<string[]>(ACCESS_KEY_SCOPES.map(([scope]) => scope).filter((scope) => scope !== "workspace:write"));
  const [accessKeyExpiry, setAccessKeyExpiry] = useState<number | null>(null);
  const [accessKeyAgentsLimited, setAccessKeyAgentsLimited] = useState(false);
  const [accessKeyAgents, setAccessKeyAgents] = useState<string[]>([]);
  const [accessKeyProjectsLimited, setAccessKeyProjectsLimited] = useState(false);
  const [accessKeyProjects, setAccessKeyProjects] = useState<string[]>([]);
  const [editingAccessKeyId, setEditingAccessKeyId] = useState<string | null>(null);
  const [editAccessKeyScopes, setEditAccessKeyScopes] = useState<string[]>([]);
  const [editAccessKeyAgentsLimited, setEditAccessKeyAgentsLimited] = useState(false);
  const [editAccessKeyAgents, setEditAccessKeyAgents] = useState<string[]>([]);
  const [editAccessKeyProjectsLimited, setEditAccessKeyProjectsLimited] = useState(false);
  const [editAccessKeyProjects, setEditAccessKeyProjects] = useState<string[]>([]);
  const [editAccessKeyPassword, setEditAccessKeyPassword] = useState("");
  const [accessKeyPlaintext, setAccessKeyPlaintext] = useState<string | null>(null);
  const [accessKeyMessage, setAccessKeyMessage] = useState<string | null>(null);
  const [accessKeyError, setAccessKeyError] = useState<string | null>(null);
  const [accessKeyBusy, setAccessKeyBusy] = useState(false);
  const [adminRequests, setAdminRequests] = useState<WebPermissionRequest[]>([]);
  const [managedGrant, setManagedGrant] = useState<WebGrant | null>(null);
  const managedAuthorizationRequest = useRef(0);
  const [adminAccounts, setAdminAccounts] = useState<WebAccount[]>([]);
  const [agentNames, setAgentNames] = useState<string[]>([]);
  const [agentCatalogLoaded, setAgentCatalogLoaded] = useState(false);
  const [serviceGrantDrafts, setServiceGrantDrafts] = useState<Record<string, ServiceGrantDraft>>({});
  const [modelAuthorizationOptions, setModelAuthorizationOptions] = useState<ModelAuthorizationOption[]>([]);
  const pendingAdminRequests = adminRequests.filter((item) => item.status === "pending");
  const modelGroups = modelAuthorizationGroups(modelAuthorizationOptions);
  const allModelScopes = [...new Set(modelAuthorizationOptions.map((option) => option.scope))];
  const isModelSelected = (selected: string[], option: ModelAuthorizationOption) => selected.includes(option.scope);
  const visibleModelOptions = account?.role === "admin"
    ? modelAuthorizationOptions
    : modelAuthorizationOptions.filter((option) => permissions && isModelSelected(permissions.grant.allowed_models, option));
  const visibleModelGroups = modelAuthorizationGroups(visibleModelOptions);
  const activeManagedAccountId = selectedManagedAccountId ?? "";
  const managedAccount = adminAccounts.find((item) => item.id === activeManagedAccountId);
  const managedAccountIsAdmin = managedAccount?.role === "admin";
  const managedGrantHasServiceScope = managedGrant !== null && (
    managedGrant.all_agents
    || (agentCatalogLoaded
      ? managedGrant.allowed_agents.some((name) => agentNames.includes(name))
      : managedGrant.allowed_agents.length > 0)
    || managedAccountIsAdmin
    || managedGrant.allowed_models.length > 0
    || managedGrant.concurrency_limit > 1
  );
  const selectedModelCount = (models: string[], allByDefault = false) => allByDefault ? allModelScopes.length : allModelScopes.filter((scope) => models.includes(scope) || modelAuthorizationOptions.some((option) => option.scope === scope && isModelSelected(models, option))).length;
  const modelSelectionComplete = (models: string[]) => allModelScopes.length > 0 && selectedModelCount(models) === allModelScopes.length;

  function modelScopeControls(selected: string[], onChange: (models: string[]) => void, disabled = false) {
    if (!modelAuthorizationOptions.length) return null;
    return <div className="web-auth-model-toolbar">
      <span>已选 {selectedModelCount(selected)} / {allModelScopes.length}</span>
      <button type="button" className="web-auth-link-button" onClick={() => onChange(allModelScopes)} disabled={disabled || modelSelectionComplete(selected)}>全选</button>
      <button type="button" className="web-auth-link-button" onClick={() => onChange([])} disabled={disabled || selectedModelCount(selected) === 0}>清空</button>
    </div>;
  }

  function modelGroupControls(group: { options: ModelAuthorizationOption[] }, selected: string[], onChange: (models: string[]) => void, disabled = false) {
    const groupScopes = [...new Set(group.options.map((option) => option.scope))];
    const selectedCount = group.options.filter((option) => isModelSelected(selected, option)).length;
    const allSelected = groupScopes.length > 0 && selectedCount === groupScopes.length;
    return <div className="web-auth-model-toolbar">
      <span>已选 {selectedCount} / {groupScopes.length}</span>
      <button type="button" className="web-auth-link-button" onClick={() => onChange([...new Set([...selected, ...groupScopes])])} disabled={disabled || allSelected}>全选此供应商</button>
      <button type="button" className="web-auth-link-button" onClick={() => onChange(selected.filter((scope) => !groupScopes.includes(scope)))} disabled={disabled || selectedCount === 0}>清空此供应商</button>
    </div>;
  }

  function modelScopeFieldset(selected: string[], onChange: (models: string[]) => void, keyPrefix: string, disabled = false) {
    return <fieldset className="web-auth-grant-scope" disabled={disabled}>
      <details className="web-auth-model-scope">
        <summary><span>授权模型</span><span className="web-auth-model-count">已选 {selectedModelCount(selected)} / {allModelScopes.length}</span></summary>
        {modelScopeControls(selected, onChange, disabled)}
        {modelGroups.length ? modelGroups.map((group) => <details className="web-auth-model-group" key={`${keyPrefix}-${group.key}`}>
          <summary>{group.title}<span className="web-auth-model-count">{group.options.filter((option) => isModelSelected(selected, option)).length} / {group.options.length}</span></summary>
          {modelGroupControls(group, selected, onChange, disabled)}
          {group.options.map((option) => <label className="web-auth-grant-toggle" key={`${keyPrefix}-${option.scope}`}><span>{option.id}</span><input type="checkbox" checked={isModelSelected(selected, option)} onChange={(event) => onChange(event.target.checked ? [...new Set([...selected, option.scope])] : selected.filter((scope) => scope !== option.scope))} /></label>)}
        </details>) : <p className="web-auth-hint">暂无可授权模型，请先由管理员配置模型。</p>}
      </details>
    </fieldset>;
  }

  useEffect(() => {
    let active = true;
    if (embedded && embeddedAccount) {
      setAccount(embeddedAccount);
      setBusy(false);
      return () => { active = false; };
    }
    if (verificationToken) {
      verificationRequestRef.current ??= api.webAuth.verifyEmail(verificationToken);
      void verificationRequestRef.current.then(() => {
        if (!active) return;
        setMessage(t("auth.emailVerified"));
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
      if (active) { setAccount(account); onAuthenticated?.(account); }
    }).catch((requestError) => {
      if (!active) return;
      if (requestError instanceof DOMException && requestError.name === "AbortError") {
        setError("登录状态检查超时，请确认 Web Runtime 正在运行后重试。");
      }
    }).finally(() => {
      if (active) setBusy(false);
    });
    return () => { active = false; };
  }, [verificationToken, embedded, embeddedAccount, t]);

  useEffect(() => {
    if (!account) return;
    if (passwordOnly) return;
    setAgentCatalogLoaded(false);
    const projectsRequest = typeof api.projects === "function" ? api.projects() : Promise.resolve([]);
    void projectsRequest.then((projects) => setProjectNames(Object.fromEntries(projects.map((project) => [project.id, project.display_name])))).catch(() => setProjectNames({}));
    if (account.role === "admin" && configManagementOnly) {
      void api.webAuth.smtpSettings().then((settings) => { setSmtp(settings); setSmtpPassword(settings.password); }).catch((requestError) => { setSmtpMessageKind("error"); setSmtpMessage(requestError instanceof Error ? requestError.message : "邮件配置读取失败"); });
    }
    if (account.role === "admin" && !accessKeysOnly && !configManagementOnly) {
      void api.webAuth.adminMfaStatus().then(({ enabled }) => setMfaEnabled(enabled)).catch((requestError) => { setMfaError(requestError instanceof Error ? requestError.message : "MFA 状态读取失败"); });
    }
    void (async () => {
      const projects = accessKeysOnly ? await projectsRequest.catch(() => []) : [];
      const catalogs = await Promise.allSettled([api.availableAgents(), ...projects.map((project) => api.availableAgents(project.id))]);
      const names = catalogs.flatMap((result) => result.status === "fulfilled" ? result.value.effective_agents.filter((agent) => agent.status === "ready").map((agent) => agent.name) : []);
      setAgentNames([...new Set(names)].sort());
      setAgentCatalogLoaded(true);
    })();
    if (accessKeysOnly || configManagementOnly) return;
    if (typeof api.profiles !== "function") return;
    void api.profiles().then(async (profiles) => {
      const catalogs = await Promise.all(profiles.map(async (profile) => {
        try { return { profile, catalog: await api.profileModels(profile.id) }; } catch { return { profile, catalog: null }; }
      }));
      const options = catalogs.flatMap(({ profile, catalog }) => {
        const ids = [...new Set([profile.model, ...(catalog?.models || []), ...(catalog?.capabilities || []).map((item) => item.model_id)].filter(Boolean))];
        return ids.map((id) => ({ id, scope: modelScopeKey(profile.id, id), profileId: profile.id, profileName: profile.name, provider: profile.provider }));
      });
      setModelAuthorizationOptions(options.filter((option, index, all) => all.findIndex((candidate) => candidate.scope === option.scope) === index));
    }).catch(() => setModelAuthorizationOptions([]));
  }, [account, accessKeysOnly, passwordOnly, authorizationOnly, configManagementOnly]);

  useEffect(() => {
    if (!account) return;
    if (passwordOnly) return;
    if (!authorizationOnly && !configManagementOnly) void api.webAuth.permissions().then(setPermissions).catch((requestError) => setPermissionMessage(requestError instanceof Error ? requestError.message : "权限目录读取失败"));
    if (!authorizationOnly && !configManagementOnly) void api.webAuth.accessKeys().then(({ items }) => setAccessKeys(items)).catch((requestError) => setAccessKeyError(requestError instanceof Error ? requestError.message : "API Key 读取失败"));
    if (!accessKeysOnly && !authorizationOnly && !configManagementOnly) {
      void api.webAuth.defaultModel()
        .then(({ default_model }) => setDefaultModelDraft(default_model ? modelScopeKey(default_model.model_profile_id, default_model.model_id) : ""))
        .catch((requestError) => setDefaultModelError(requestError instanceof Error ? requestError.message : "默认模型读取失败"));
    }
    if (account.role === "admin" && authorizationOnly) void api.webAuth.adminPermissionRequests().then(({ items }) => setAdminRequests(items)).catch(() => undefined);
    if (account.role === "admin" && authorizationOnly) void api.webAuth.adminAccounts().then(({ items }) => setAdminAccounts(items)).catch(() => undefined);
  }, [account, accessKeysOnly, passwordOnly, authorizationOnly, configManagementOnly]);

  async function saveDefaultModel() {
    const selected = visibleModelOptions.find((option) => option.scope === defaultModelDraft);
    if (!selected || defaultModelBusy) return;
    setDefaultModelBusy(true);
    setDefaultModelMessage(null);
    setDefaultModelError(null);
    try {
      const result = await api.webAuth.saveDefaultModel({ model_profile_id: selected.profileId, model_id: selected.id });
      setDefaultModelDraft(modelScopeKey(result.default_model.model_profile_id, result.default_model.model_id));
      setDefaultModelMessage("个人默认模型已保存。新建聊天和后台新建的定时任务会使用它。聊天内切换模型只影响当前聊天。");
    } catch (requestError) {
      setDefaultModelError(requestError instanceof Error ? requestError.message : "默认模型保存失败");
    } finally {
      setDefaultModelBusy(false);
    }
  }

  async function createAccessKey(event: FormEvent) {
    event.preventDefault();
    setAccessKeyBusy(true);
    setAccessKeyError(null);
    setAccessKeyMessage(null);
    setAccessKeyPlaintext(null);
    try {
      const result = await api.webAuth.createAccessKey({
        name: accessKeyName,
        password: accessKeyPassword,
        scopes: accessKeyScopes,
        allowed_agents: accessKeyAgentsLimited ? accessKeyAgents : null,
        project_ids: accessKeyProjectsLimited ? accessKeyProjects : null,
        expires_in_days: accessKeyExpiry,
      });
      setAccessKeys((items) => [result.item, ...items.filter((item) => item.id !== result.item.id)]);
      setAccessKeyPlaintext(result.access_key);
      setAccessKeyName("");
      setAccessKeyPassword("");
      setAccessKeyMessage("API Key 已创建。明文只显示这一次，请立即复制保存。");
    } catch (requestError) {
      setAccessKeyError(requestError instanceof Error ? requestError.message : "API Key 创建失败");
    } finally {
      setAccessKeyBusy(false);
    }
  }

  async function revokeAccessKey(id: string) {
    setAccessKeyBusy(true);
    setAccessKeyError(null);
    setAccessKeyMessage(null);
    try {
      const { item } = await api.webAuth.revokeAccessKey(id);
      setAccessKeys((items) => items.map((current) => current.id === item.id ? item : current));
      setAccessKeyMessage("API Key 已撤销。");
    } catch (requestError) {
      setAccessKeyError(requestError instanceof Error ? requestError.message : "API Key 撤销失败");
    } finally {
      setAccessKeyBusy(false);
    }
  }

  function beginEditAccessKey(item: WebAccessKey) {
    setEditingAccessKeyId(item.id);
    setEditAccessKeyScopes(item.scopes);
    setEditAccessKeyAgentsLimited(item.allowed_agents !== null);
    setEditAccessKeyAgents(item.allowed_agents || []);
    setEditAccessKeyProjectsLimited(item.project_ids !== null);
    setEditAccessKeyProjects(item.project_ids || []);
    setEditAccessKeyPassword("");
    setAccessKeyError(null);
    setAccessKeyMessage(null);
  }

  async function saveAccessKeyPermissions(event: FormEvent, id: string) {
    event.preventDefault();
    setAccessKeyBusy(true);
    setAccessKeyError(null);
    setAccessKeyMessage(null);
    try {
      const { item } = await api.webAuth.updateAccessKey(id, {
        password: editAccessKeyPassword,
        scopes: editAccessKeyScopes,
        allowed_agents: editAccessKeyAgentsLimited ? editAccessKeyAgents : null,
        project_ids: editAccessKeyProjectsLimited ? editAccessKeyProjects : null,
      });
      setAccessKeys((items) => items.map((current) => current.id === item.id ? item : current));
      setEditingAccessKeyId(null);
      setEditAccessKeyPassword("");
      setAccessKeyMessage("API Key 权限已更新，后续请求立即生效。");
    } catch (requestError) {
      setAccessKeyError(requestError instanceof Error ? requestError.message : "API Key 权限更新失败");
    } finally {
      setAccessKeyBusy(false);
    }
  }

  async function logout() {
    setBusy(true);
    try {
      await api.webAuth.logout();
      setAccount(null);
      onAuthenticated?.(null);
      setMessage(null);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Logout failed");
    } finally {
      setBusy(false);
    }
  }

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPasswordChangeBusy(true);
    setPasswordChangeError(null);
    try {
      await api.webAuth.changePassword({ current_password: currentPassword, new_password: newPassword, new_password_confirm: newPasswordConfirm });
      setAccount(null);
      onAuthenticated?.(null);
      setMessage("密码已修改，请使用新密码重新登录。");
      setCurrentPassword("");
      setNewPassword("");
      setNewPasswordConfirm("");
    } catch (requestError) {
      setPasswordChangeError(requestError instanceof Error ? requestError.message : "密码修改失败");
    } finally {
      setPasswordChangeBusy(false);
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
      setSmtpPassword(saved.password);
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

  async function copySmtpPassword() {
    try {
      await navigator.clipboard.writeText(smtpPassword);
      setSmtpMessageKind("success");
      setSmtpMessage("SMTP 授权码已复制。");
    } catch {
      setSmtpMessageKind("error");
      setSmtpMessage("复制失败，请检查浏览器剪贴板权限。");
    }
  }

  async function beginMfaEnrollment() {
    setMfaBusy(true);
    setMfaError(null);
    setMfaMessage(null);
    try {
      const enrollment = await api.webAuth.beginAdminMfaEnrollment(mfaPassword);
      setMfaEnrollment(enrollment);
      setMfaPassword("");
      setMfaMessage("请将密钥添加到验证器，确认验证码后才会启用 MFA。恢复码只显示这一次，请妥善保存。");
    } catch (requestError) {
      setMfaError(requestError instanceof Error ? requestError.message : "MFA 初始化失败");
    } finally {
      setMfaBusy(false);
    }
  }

  async function confirmMfaEnrollment() {
    setMfaBusy(true);
    setMfaError(null);
    setMfaMessage(null);
    try {
      await api.webAuth.confirmAdminMfaEnrollment(mfaActionCode);
      setMfaEnabled(true);
      setMfaEnrollment(null);
      setMfaActionCode("");
      setMfaMessage("MFA 已启用，请重新登录。");
      setAccount(null);
      onAuthenticated?.(null);
    } catch (requestError) {
      setMfaError(requestError instanceof Error ? requestError.message : "MFA 验证失败");
    } finally {
      setMfaBusy(false);
    }
  }

  async function disableMfa() {
    setMfaBusy(true);
    setMfaError(null);
    setMfaMessage(null);
    try {
      await api.webAuth.disableAdminMfa(mfaActionCode, mfaPassword);
      setMfaEnabled(false);
      setMfaActionCode("");
      setMfaPassword("");
      setMfaMessage("MFA 已停用。");
    } catch (requestError) {
      setMfaError(requestError instanceof Error ? requestError.message : "MFA 停用失败");
    } finally {
      setMfaBusy(false);
    }
  }

  async function submitPermissionRequest(kind: WebPermissionRequest["kind"]) {
    setPermissionBusy(true);
    setPermissionMessage(null);
    try {
      await api.webAuth.requestPermission(kind, { reason: "用户从 Web 权限页提交" });
      setPermissionMessage("申请已提交，批准前不会改变当前有效权限。");
    } catch (requestError) {
      setPermissionMessage(requestError instanceof Error ? requestError.message : "权限申请失败");
    } finally {
      // Always resync: server-side state decides whether the button stays enabled.
      await api.webAuth.permissions().then(setPermissions).catch(() => undefined);
      // Admins are their own approver too; without this the request only shows after a reload.
      if (account?.role === "admin") {
        await api.webAuth.adminPermissionRequests().then(({ items }) => setAdminRequests(items)).catch(() => undefined);
      }
      setPermissionBusy(false);
    }
  }

  // Gates follow the *effective* grant from the server. Request history is only an audit trail:
  // a grant revoked by an admin must immediately become re-requestable.
  const permissionActions = (["api_access", "service_grant"] as const).map((kind) => {
    const label = kind === "api_access" ? "API 使用资格" : "服务权限";
    const latest = permissions?.requests.find((item) => item.kind === kind);
    if (permissions?.effective[kind]) {
      return { kind, label: `${label}已开通`, disabled: true, disabledReason: "当前账号已具备该权限，无需重复申请。" };
    }
    if (latest?.status === "pending") {
      return { kind, label: `${label}审核中`, disabled: true, disabledReason: "申请正在等待管理员审批。" };
    }
    return { kind, label: `申请${label === "API 使用资格" ? " API 使用资格" : "服务权限"}`, disabled: false, disabledReason: null };
  });

  function accountLabel(accountId: string): string {
    const found = adminAccounts.find((item) => item.id === accountId);
    return found ? `${found.display_name}（${found.login}）` : accountId;
  }

  function serviceGrantDraft(item: WebPermissionRequest): ServiceGrantDraft {
    const payload = item.payload;
    const agents = Array.isArray(payload.allowed_agents) ? payload.allowed_agents.filter((value): value is string => typeof value === "string") : [];
    const models = Array.isArray(payload.allowed_models) ? payload.allowed_models.filter((value): value is string => typeof value === "string") : [];
    return serviceGrantDrafts[item.id] ?? {
      all_agents: payload.all_agents === true,
      allowed_agents: agents,
      allowed_models: models,
      monthly_quota_fen: 0,
      concurrency_limit: typeof payload.concurrency_limit === "number" && Number.isFinite(payload.concurrency_limit) ? payload.concurrency_limit : 3,
    };
  }

  function updateServiceGrantDraft(item: WebPermissionRequest, patch: Partial<ServiceGrantDraft>) {
    setServiceGrantDrafts((drafts) => ({ ...drafts, [item.id]: { ...serviceGrantDraft(item), ...patch } }));
  }

  function serviceGrantDraftIsMeaningful(draft: ServiceGrantDraft): boolean {
    return draft.all_agents || draft.allowed_agents.length > 0 || (draft.allowed_models?.length ?? 0) > 0 || draft.concurrency_limit > 1;
  }

  async function reviewPermission(item: WebPermissionRequest, approved: boolean, grant?: ServiceGrantDraft) {
    setPermissionBusy(true);
    setPermissionMessage(null);
    try {
      await api.webAuth.reviewPermission(item.id, approved, grant ? {
        all_agents: grant.all_agents,
        allowed_agents: grant.allowed_agents,
        allowed_models: grant.allowed_models,
        concurrency_limit: grant.concurrency_limit,
      } : undefined);
      setAdminRequests((items) => items.filter((pending) => pending.id !== item.id));
      setServiceGrantDrafts((drafts) => { const next = { ...drafts }; delete next[item.id]; return next; });
      setPermissionMessage(approved ? "已批准，授权已立即生效。" : "已拒绝，账号权限未变更。");
      // Keep the admin grant form truthful: approving mutates the live grant.
      if (approved && activeManagedAccountId === item.account_id) {
        setManagedGrant((await api.webAuth.adminAuthorization(item.account_id)).grant);
      }
      setPermissions(await api.webAuth.permissions());
    } catch (requestError) {
      setPermissionMessage(requestError instanceof Error ? requestError.message : "审批失败");
    } finally { setPermissionBusy(false); }
  }

  // Selecting an account loads its grant automatically; there is no separate confirm step.
  async function loadManagedAuthorization(accountId: string) {
    const requestId = ++managedAuthorizationRequest.current;
    setManagedGrant(null);
    setPermissionMessage(null);
    if (!accountId) { setPermissionBusy(false); return; }
    setPermissionBusy(true);
    try {
      const result = await api.webAuth.adminAuthorization(accountId);
      if (requestId === managedAuthorizationRequest.current && result.grant.account_id === accountId) {
        setManagedGrant(result.grant);
      } else if (requestId === managedAuthorizationRequest.current) {
        setPermissionMessage("授权读取结果与所选账号不一致，请重新选择账号。");
      }
    } catch (requestError) {
      if (requestId === managedAuthorizationRequest.current) {
        setPermissionMessage(requestError instanceof Error ? requestError.message : "账号授权读取失败");
      }
    } finally {
      if (requestId === managedAuthorizationRequest.current) setPermissionBusy(false);
    }
  }

  useEffect(() => {
    if (selectedManagedAccountId !== undefined) void loadManagedAuthorization(selectedManagedAccountId);
  }, [selectedManagedAccountId]);

  async function saveManagedAuthorization() {
    if (!managedGrant || managedGrant.account_id !== activeManagedAccountId) return;
    const accountId = managedGrant.account_id;
    const requestId = managedAuthorizationRequest.current;
    setPermissionBusy(true);
    setPermissionMessage(null);
    try {
      const allowedAgents = agentCatalogLoaded
        ? managedGrant.allowed_agents.filter((name) => agentNames.includes(name))
        : managedGrant.allowed_agents;
      const result = await api.webAuth.saveAuthorization(accountId, {
        api_enabled: managedGrant.api_enabled, service_enabled: managedGrant.service_enabled,
        all_agents: managedGrant.all_agents,
        allowed_agents: allowedAgents,
        allowed_models: managedGrant.allowed_models,
        concurrency_limit: managedGrant.concurrency_limit,
      });
      if (requestId === managedAuthorizationRequest.current && activeManagedAccountId === accountId) {
        setManagedGrant(result.grant);
        setPermissionMessage("账号授权已更新。");
      }
      // Revoking a grant must unlock re-application immediately for the affected account view.
      if (result.grant.account_id === account?.id) setPermissions(await api.webAuth.permissions());
    } catch (requestError) {
      if (requestId === managedAuthorizationRequest.current && activeManagedAccountId === accountId) {
        setPermissionMessage(requestError instanceof Error ? requestError.message : "账号授权保存失败");
      }
    } finally {
      if (requestId === managedAuthorizationRequest.current) setPermissionBusy(false);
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
        const result = await api.webAuth.register({ login, email, display_name: displayName, password, password_confirm: passwordConfirm, invite_code: inviteCode.trim() });
        if (result.code === "username_exists") {
          setError(t("auth.usernameExists"));
          return;
        }
        setMessage(t("auth.registrationSubmitted"));
        setMode("login");
        setPassword("");
        setPasswordConfirm("");
        setInviteCode("");
      } else if (mode === "mfa") {
        if (!mfaChallenge) throw new Error("MFA 登录状态已失效，请重新登录。");
        const result = await api.webAuth.loginMfa(mfaChallenge, mfaCode);
        setAccount(result.account);
        setMfaChallenge(null);
        setMfaCode("");
        onAuthenticated?.(result.account);
      } else {
        const result = await api.webAuth.login(login, password);
        if ("mfa_required" in result && result.mfa_required) {
          setMfaChallenge(result.challenge_token);
          setMfaCode("");
          setMode("mfa");
          setPassword("");
          setMessage("请输入管理员验证器中的 6 位验证码，或输入一次性恢复码。");
        } else if ("account" in result) {
          setAccount(result.account);
          onAuthenticated?.(result.account);
        }
      }
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  if (busy && !error && !message) return <main className="web-auth-page"><div className="web-auth-panel"><p>{mode === "verify" ? "正在验证邮箱…" : mode === "mfa" ? "正在验证 MFA…" : "正在检查登录状态…"}</p></div></main>;

  if (account) return (
    <main className={`${embedded ? "web-auth-embedded" : "web-auth-page web-auth-shell"}${accessKeysOnly ? " access-keys-only" : ""}${passwordOnly ? " password-only" : ""}`}>{!embedded && <aside className="web-auth-sidebar" aria-label="Web 后台导航"><div className="web-auth-brand">HyperAgent <span>Web</span></div><nav><a className="active" href="#permissions">权限与资源</a><a href="#keys">API Key</a><a href="#activity">运行与审计</a>{account.role === "admin" && <><a href="#authorization">账号授权</a><a href="#mfa">管理员 MFA</a><a href="#smtp">邮件服务</a></>}</nav><div className="web-auth-sidebar-account"><strong>{account.display_name}</strong><span>{account.role === "admin" ? "管理员" : "用户"}</span></div></aside>}<section className={`web-auth-panel web-auth-workspace${embedded ? " web-auth-embedded-content" : ""}`} aria-labelledby="web-auth-title">
      {embedded ? hideEmbeddedHeader ? null : <header className="settings-page-header web-auth-account-page-header"><div><span className="eyebrow">{configManagementOnly ? "管理 / SMTP" : authorizationOnly ? "管理 / 授权" : passwordOnly ? "账号 / 安全" : accessKeysOnly ? "账号与权限 / API Key" : "账号信息"}</span><h1>{configManagementOnly ? "SMTP服务管理" : authorizationOnly ? "授权管理" : passwordOnly ? "密码管理" : accessKeysOnly ? "API Key" : "账号"}</h1><p>{configManagementOnly ? "管理邮件发送服务配置。" : authorizationOnly ? "管理账号的服务权限，并处理权限申请。" : passwordOnly ? "更新当前账号的登录密码。" : accessKeysOnly ? "管理用于客户端和程序调用的 API Key。" : "查看当前登录账号信息、有效权限与项目归属。"}</p>{!configManagementOnly && <p className="web-auth-account-identity">已登录：{account.display_name} · {account.role === "admin" ? "管理员" : "用户"}</p>}</div><button className="web-auth-secondary web-auth-logout-button" type="button" onClick={() => void logout()} disabled={busy} title="退出登录" aria-label="退出登录"><LogOut size={16} aria-hidden="true" /></button></header> : <div className="web-auth-header"><div><h1 id="web-auth-title">HyperAgent Web</h1><p className="web-auth-subtitle">已登录：{account.display_name} · {account.role === "admin" ? "管理员" : "用户"}</p></div><div className="web-auth-header-actions"><button className="web-auth-submit" type="button" onClick={() => onEnterWorkspace?.()}>进入工作区</button><button className="web-auth-secondary" type="button" onClick={() => void logout()} disabled={busy}>退出登录</button></div></div>}
      {!accessKeysOnly && !passwordOnly && !authorizationOnly && !configManagementOnly && <section id="permissions" className="web-auth-section"><h2>我的权限与资源</h2><p className="web-auth-hint">这里只显示当前账号有效的服务授权和项目归属；申请批准前不会改变权限。</p>
        {permissions && <div className="web-auth-summary"><div><span>API 使用</span><strong>{permissions.grant.api_enabled ? "已启用" : "未启用"}</strong></div><div><span>并发上限</span><strong>{permissions.grant.concurrency_limit}</strong></div><div><span>项目数</span><strong>{permissions.projects.length}</strong></div></div>}
        {permissions && <div className="web-auth-columns"><div><h3>可用平台 Agent</h3><p>{permissions.grant.all_agents ? "全部内置与全局 Agent" : permissions.grant.allowed_agents.length ? permissions.grant.allowed_agents.join("、") : "暂无已授权平台 Agent"}</p></div><div><h3>项目</h3><p>{permissions.projects.length ? permissions.projects.map((id) => projectNames[id] || id).join("、") : "暂无归属项目"}</p></div></div>}
        {permissions && <div className="web-auth-authorized-models"><h3>已授权模型</h3>{account.role === "admin" ? <p className="web-auth-hint">管理员默认拥有全部模型。</p> : visibleModelGroups.length ? visibleModelGroups.map((group) => <div className="web-auth-model-group" key={`visible-${group.key}`}><h4>{group.title}</h4><p>{group.options.map((option) => option.id).join("、")}</p></div>) : <p className="web-auth-hint">暂无已授权模型，请联系管理员开通服务权限。</p>}</div>}
        <div className="web-auth-default-model">
          <label htmlFor="web-auth-default-model">个人默认模型</label>
          <p className="web-auth-hint">新建聊天和从任务后台新建的定时任务会使用该模型；聊天内切换只影响当前聊天。</p>
          <div className="web-auth-default-model-controls">
            <select id="web-auth-default-model" value={defaultModelDraft} onChange={(event) => { setDefaultModelDraft(event.target.value); setDefaultModelMessage(null); setDefaultModelError(null); }} disabled={defaultModelBusy || !visibleModelOptions.length}>
              <option value="">请选择已授权模型</option>
              {visibleModelGroups.map((group) => <optgroup key={group.key} label={group.title}>{group.options.map((option) => <option key={option.scope} value={option.scope}>{option.id}</option>)}</optgroup>)}
            </select>
            <button className="web-auth-submit" type="button" onClick={() => void saveDefaultModel()} disabled={defaultModelBusy || !visibleModelOptions.some((option) => option.scope === defaultModelDraft)}>
              {defaultModelBusy ? "保存中…" : "保存默认模型"}
            </button>
          </div>
          {!visibleModelOptions.length && <p className="web-auth-hint">当前没有可设为默认的已授权模型。</p>}
          {defaultModelError && <p className="web-auth-error" role="alert">{defaultModelError}</p>}
          {defaultModelMessage && <p className="web-auth-message" role="status">{defaultModelMessage}</p>}
        </div>
        {permissionMessage && <p className="web-auth-message" role="status">{permissionMessage}</p>}
        <div className="web-auth-actions">
          {permissionActions.map((action) => <button key={action.kind} className="web-auth-secondary" type="button" onClick={() => void submitPermissionRequest(action.kind)} disabled={permissionBusy || action.disabled} title={action.disabledReason ?? undefined}>{action.label}</button>)}
        </div>
      </section>}
      {embedded && !accessKeysOnly && !authorizationOnly && !configManagementOnly && <section id="password" className="web-auth-section web-auth-password-settings">
        <h2>修改登录密码</h2>
        <p className="web-auth-hint">修改密码后，所有已登录设备都会退出，需要使用新密码重新登录。</p>
        {passwordChangeError && <p className="web-auth-error" role="alert">{passwordChangeError}</p>}
        <form className="web-auth-password-form" onSubmit={(event) => void changePassword(event)}>
          <label>当前登录密码<input type="password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} autoComplete="current-password" required maxLength={128} /></label>
          <label>新密码<input type="password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} autoComplete="new-password" required minLength={12} maxLength={128} /></label>
          <label>确认新密码<input type="password" value={newPasswordConfirm} onChange={(event) => setNewPasswordConfirm(event.target.value)} autoComplete="new-password" required minLength={12} maxLength={128} /></label>
          <div className="web-auth-actions"><button className="web-auth-submit" type="submit" disabled={passwordChangeBusy || newPassword.length < 12 || newPassword !== newPasswordConfirm}>{passwordChangeBusy ? "正在修改…" : "修改密码"}</button></div>
        </form>
      </section>}
      {accessKeysOnly && <section id="keys" className="web-auth-section">
        <h2>API Key</h2>
        <p className="web-auth-hint">API Key 用于程序调用 Web 服务，权限不能超过当前账号授权。创建和修改权限时需验证当前密码，密钥明文只展示一次。</p>
        {accessKeyError && <p className="web-auth-error" role="alert">{accessKeyError}</p>}
        {accessKeyMessage && <p className="web-auth-message" role="status">{accessKeyMessage}</p>}
        {accessKeyPlaintext && <div className="web-auth-key-secret"><code>{accessKeyPlaintext}</code><button className="web-auth-submit web-auth-key-copy" type="button" title="复制 API Key" aria-label="复制 API Key" onClick={() => { void navigator.clipboard?.writeText(accessKeyPlaintext).then(() => setAccessKeyMessage("API Key 已复制。"), () => setAccessKeyError("复制失败，请手动复制密钥。")); }}><Copy size={16} aria-hidden="true" /></button></div>}
        <form className="web-auth-key-form" onSubmit={(event) => void createAccessKey(event)}>
          <label>名称<input value={accessKeyName} onChange={(event) => setAccessKeyName(event.target.value)} required maxLength={80} placeholder="例如：CI 部署" /></label>
          <label>当前密码<input type="password" value={accessKeyPassword} onChange={(event) => setAccessKeyPassword(event.target.value)} required autoComplete="current-password" /></label>
          <label>有效期<select value={accessKeyExpiry ?? "permanent"} onChange={(event) => setAccessKeyExpiry(event.target.value === "permanent" ? null : Number(event.target.value))}><option value="permanent">永久</option><option value={30}>30 天</option><option value={90}>90 天</option></select></label>
          <fieldset className="web-auth-key-scopes web-auth-key-scope-grid"><legend>操作范围</legend>{ACCESS_KEY_SCOPES.map(([scope, label]) => <label className="web-auth-grant-toggle" key={scope}><span>{label}<small>{scope}</small></span><input type="checkbox" checked={accessKeyScopes.includes(scope)} onChange={(event) => setAccessKeyScopes((selected) => event.target.checked ? [...new Set([...selected, scope])] : selected.filter((item) => item !== scope))} /></label>)}</fieldset>
          <fieldset className="web-auth-key-scopes">
            <legend>Agent 范围</legend>
            <div className="web-auth-key-limit-row"><label className="web-auth-grant-toggle"><input type="checkbox" checked={accessKeyAgentsLimited} onChange={(event) => setAccessKeyAgentsLimited(event.target.checked)} /><span>限制到指定 Agent</span></label><span className="web-auth-hint">不勾选时可使用当前账号有权访问的全部 Agent</span></div>
            {accessKeyAgentsLimited && (agentNames.length ? <div className="web-auth-key-options web-auth-key-scope-grid">{agentNames.map((name) => <label className="web-auth-grant-toggle" key={name}><span>{name}</span><input type="checkbox" checked={accessKeyAgents.includes(name)} onChange={(event) => setAccessKeyAgents((selected) => event.target.checked ? [...new Set([...selected, name])] : selected.filter((item) => item !== name))} /></label>)}</div> : <p className="web-auth-hint">当前没有可列出的 Agent；如需限制，请先由管理员配置并授权 Agent。</p>)}
          </fieldset>
          <fieldset className="web-auth-key-scopes">
            <legend>项目范围</legend>
            <div className="web-auth-key-limit-row"><label className="web-auth-grant-toggle"><input type="checkbox" checked={accessKeyProjectsLimited} onChange={(event) => setAccessKeyProjectsLimited(event.target.checked)} /><span>限制到指定项目</span></label><span className="web-auth-hint">不勾选时可访问当前账号有权访问的全部项目</span></div>
            {accessKeyProjectsLimited && <div className="web-auth-key-options web-auth-key-scope-grid">{permissions?.projects.map((id) => <label className="web-auth-grant-toggle" key={id}><span>{projectNames[id] || id}</span><input type="checkbox" checked={accessKeyProjects.includes(id)} onChange={(event) => setAccessKeyProjects((selected) => event.target.checked ? [...new Set([...selected, id])] : selected.filter((item) => item !== id))} /></label>)}{!permissions?.projects.length && <p className="web-auth-hint">当前账号没有可限制的项目。</p>}</div>}
          </fieldset>
          <div className="web-auth-actions"><button className="web-auth-submit" type="submit" disabled={accessKeyBusy || !permissions?.effective.api_access || !permissions.effective.service_grant || accessKeyScopes.length === 0}>{accessKeyBusy ? "处理中…" : "创建 API Key"}</button></div>
          {(!permissions?.effective.api_access || !permissions.effective.service_grant) && <p className="web-auth-hint">创建 API Key 前需要先开通 API 使用资格和服务权限。</p>}
        </form>
        <div className="web-auth-key-list" aria-label="API Key 列表">{accessKeys.length ? accessKeys.map((item) => <article className="web-auth-key-item" key={item.id}>
          <div className="web-auth-key-heading"><div><strong>{item.name}</strong><code>{item.display_prefix}…</code></div><span className={`web-auth-key-status status-${item.status}`}>{item.status === "active" ? "有效" : item.status === "expired" ? "已过期" : "已撤销"}</span></div>
          <p>范围：{item.scopes.map((scope) => ACCESS_KEY_SCOPES.find(([key]) => key === scope)?.[1] || scope).join("、")}</p>
          <p>Agent：{item.allowed_agents === null ? "继承账号授权" : item.allowed_agents.length ? item.allowed_agents.join("、") : "无"}；项目：{item.project_ids === null ? "继承账号授权" : item.project_ids.length ? item.project_ids.map((id) => projectNames[id] || id).join("、") : "无"}</p>
          <p className="web-auth-key-meta">创建 {new Date(item.created_at).toLocaleString()} · 到期 {item.expires_at ? new Date(item.expires_at).toLocaleString() : "永久"} · 最近使用 {item.last_used_at ? new Date(item.last_used_at).toLocaleString() : "从未"}</p>
          {item.status === "active" && editingAccessKeyId !== item.id && <div className="web-auth-key-item-actions"><button className="web-auth-secondary" type="button" onClick={() => beginEditAccessKey(item)} disabled={accessKeyBusy}>修改权限</button><button className="web-auth-danger" type="button" onClick={() => void revokeAccessKey(item.id)} disabled={accessKeyBusy}>撤销</button></div>}
          {item.status === "active" && editingAccessKeyId === item.id && <form className="web-auth-key-form" onSubmit={(event) => void saveAccessKeyPermissions(event, item.id)}>
            <fieldset className="web-auth-key-scopes web-auth-key-scope-grid"><legend>操作范围</legend>{ACCESS_KEY_SCOPES.map(([scope, label]) => <label className="web-auth-grant-toggle" key={scope}><span>{label}<small>{scope}</small></span><input type="checkbox" checked={editAccessKeyScopes.includes(scope)} onChange={(event) => setEditAccessKeyScopes((selected) => event.target.checked ? [...new Set([...selected, scope])] : selected.filter((value) => value !== scope))} /></label>)}</fieldset>
            <fieldset className="web-auth-key-scopes"><legend>Agent 范围</legend><div className="web-auth-key-limit-row"><label className="web-auth-grant-toggle"><input type="checkbox" checked={editAccessKeyAgentsLimited} onChange={(event) => setEditAccessKeyAgentsLimited(event.target.checked)} /><span>限制到指定 Agent</span></label><span className="web-auth-hint">不勾选时可使用当前账号有权访问的全部 Agent</span></div>{editAccessKeyAgentsLimited && <div className="web-auth-key-options web-auth-key-scope-grid">{agentNames.map((name) => <label className="web-auth-grant-toggle" key={name}><span>{name}</span><input type="checkbox" checked={editAccessKeyAgents.includes(name)} onChange={(event) => setEditAccessKeyAgents((selected) => event.target.checked ? [...new Set([...selected, name])] : selected.filter((value) => value !== name))} /></label>)}</div>}</fieldset>
            <fieldset className="web-auth-key-scopes"><legend>项目范围</legend><div className="web-auth-key-limit-row"><label className="web-auth-grant-toggle"><input type="checkbox" checked={editAccessKeyProjectsLimited} onChange={(event) => setEditAccessKeyProjectsLimited(event.target.checked)} /><span>限制到指定项目</span></label><span className="web-auth-hint">不勾选时可访问当前账号有权访问的全部项目</span></div>{editAccessKeyProjectsLimited && <div className="web-auth-key-options web-auth-key-scope-grid">{permissions?.projects.map((id) => <label className="web-auth-grant-toggle" key={id}><span>{projectNames[id] || id}</span><input type="checkbox" checked={editAccessKeyProjects.includes(id)} onChange={(event) => setEditAccessKeyProjects((selected) => event.target.checked ? [...new Set([...selected, id])] : selected.filter((value) => value !== id))} /></label>)}</div>}</fieldset>
            <label>当前密码<input type="password" value={editAccessKeyPassword} onChange={(event) => setEditAccessKeyPassword(event.target.value)} required autoComplete="current-password" /></label>
            <div className="web-auth-actions web-auth-key-action-row"><button className="web-auth-submit" type="submit" disabled={accessKeyBusy || editAccessKeyScopes.length === 0}>{accessKeyBusy ? "处理中…" : "保存权限"}</button><button className="web-auth-secondary" type="button" onClick={() => setEditingAccessKeyId(null)} disabled={accessKeyBusy}>取消</button><button className="web-auth-danger" type="button" onClick={() => void revokeAccessKey(item.id)} disabled={accessKeyBusy}>撤销</button></div>
          </form>}
        </article>) : <p className="web-auth-hint">暂无 API Key。</p>}</div>
      </section>}
      {authorizationOnly && account.role === "admin" && <section id="authorization" className="web-auth-section"><h2>待处理授权申请</h2>
        {pendingAdminRequests.length ? pendingAdminRequests.map((item) => {
        const draft = item.kind === "service_grant" ? serviceGrantDraft(item) : null;
        const approveDisabled = permissionBusy || (draft !== null && !serviceGrantDraftIsMeaningful(draft));
        return <div className={`web-auth-request${draft ? " web-auth-request-service" : ""}`} key={item.id}>
          <div className="web-auth-request-content">
            <strong>{item.kind === "api_access" ? "API 使用资格" : "服务权限"}</strong>
            <span>{accountLabel(item.account_id)}</span>
            {draft && <div className="web-auth-request-grant">
              <p className="web-auth-request-note">请在此申请条目中填写批准后的 Agent、模型和并发范围。</p>
              <label className="web-auth-request-grant-toggle"><span>全部平台 Agent</span><input aria-label={`全部平台 Agent（${accountLabel(item.account_id)}）`} type="checkbox" checked={draft.all_agents} onChange={(event) => updateServiceGrantDraft(item, { all_agents: event.target.checked, allowed_agents: event.target.checked ? [] : draft.allowed_agents })} /></label>
              {!draft.all_agents && <label>Agent（逗号分隔）<input aria-label={`授权 Agent（${accountLabel(item.account_id)}）`} value={draft.allowed_agents.join(", ")} onChange={(event) => updateServiceGrantDraft(item, { allowed_agents: event.target.value.split(",").map((value) => value.trim()).filter(Boolean) })} placeholder="例如 writer, reviewer" /></label>}
              {draft.all_agents && <p className="web-auth-request-note">批准后可使用当前及未来配置的全部内置与全局 Agent；项目内 Agent 随项目访问权使用。</p>}
              {modelScopeFieldset(draft.allowed_models || [], (models) => updateServiceGrantDraft(item, { allowed_models: models }), item.id)}
              <div className="web-auth-request-grant-fields">
                <label>并发上限<input aria-label={`并发上限（${accountLabel(item.account_id)}）`} type="number" min={1} value={draft.concurrency_limit} onChange={(event) => updateServiceGrantDraft(item, { concurrency_limit: Number(event.target.value) })} /></label>
              </div>
              {!serviceGrantDraftIsMeaningful(draft) && <p className="web-auth-request-note">至少授权一个模型或 Agent，或将并发上限设为 2 以上后才能批准。</p>}
            </div>}
          </div>
          <div className="web-auth-actions"><button className="web-auth-secondary" type="button" onClick={() => void reviewPermission(item, false)} disabled={permissionBusy}>拒绝</button><button className="web-auth-submit" type="button" onClick={() => void reviewPermission(item, true, draft ?? undefined)} disabled={approveDisabled}>批准</button></div>
        </div>;
      }) : <p className="web-auth-hint">暂无待处理申请。</p>}</section>}
      {authorizationOnly && account.role === "admin" && <section id="access" className="web-auth-section">
        <h2>账号授权</h2>
        <div className="web-auth-account-save"><button className="web-auth-submit" type="button" onClick={() => void saveManagedAuthorization()} disabled={!managedGrant || managedGrant.account_id !== activeManagedAccountId || permissionBusy || (managedGrant.service_enabled && !managedGrantHasServiceScope)}>保存账号授权</button></div>
        <p className="web-auth-hint">在上方“账号状态”中选择账号后，这里会自动载入其当前授权，无需再次确认。</p>
        {managedGrant && <div className="web-auth-grant-form">
          <label className="web-auth-grant-toggle"><span>API 使用资格</span><input type="checkbox" checked={managedGrant.api_enabled} onChange={(event) => setManagedGrant({ ...managedGrant, api_enabled: event.target.checked })} /></label>
          <label className="web-auth-grant-toggle"><span>服务权限（Agent / 并发）</span><input type="checkbox" checked={managedGrant.service_enabled} onChange={(event) => setManagedGrant({ ...managedGrant, service_enabled: event.target.checked })} /></label>
          <p className="web-auth-hint">服务权限控制该账号可使用的模型、平台 Agent 与并发上限。项目内 Agent 随账号的项目访问权使用。</p>
          <fieldset className="web-auth-grant-limits" disabled={!managedGrant.service_enabled}>
            <label>并发上限<input type="number" min={1} value={managedGrant.concurrency_limit} onChange={(event) => setManagedGrant({ ...managedGrant, concurrency_limit: Number(event.target.value) })} /></label>
          </fieldset>
          <p id="web-auth-grant-scope-hint" className="web-auth-hint">{!managedGrant.service_enabled ? "未开启服务权限，下方模型、Agent 与并发上限不生效。" : managedGrantHasServiceScope ? "服务权限已开启，可调整下方范围。" : "请至少勾选一个平台 Agent、授权一个模型，或将并发上限设为 2 以上。"}</p>
          <fieldset className="web-auth-grant-scope" disabled={!managedGrant.service_enabled}>
            {managedAccountIsAdmin ? <p className="web-auth-hint">管理员角色始终可使用全部内置与全局 Agent，账号 Agent 范围不限制管理员。</p> : <><p className="web-auth-hint">默认授权全部内置与全局 Agent；限制后，仅能使用勾选的 Agent。</p>
              <label className="web-auth-grant-toggle"><span>授权Agent选择</span><input type="checkbox" checked={!managedGrant.all_agents} onChange={(event) => setManagedGrant({ ...managedGrant, all_agents: !event.target.checked, allowed_agents: event.target.checked ? managedGrant.allowed_agents : [] })} /></label>
              {!managedGrant.all_agents && (agentCatalogLoaded ? agentNames.length ? <div className="web-auth-key-options web-auth-platform-agent-options">{agentNames.map((name) => <label className="web-auth-grant-toggle" key={name}><input type="checkbox" checked={managedGrant.allowed_agents.includes(name)} onChange={(event) => setManagedGrant({ ...managedGrant, allowed_agents: event.target.checked ? [...new Set([...managedGrant.allowed_agents, name])] : managedGrant.allowed_agents.filter((agent) => agent !== name) })} /><span>{name}</span></label>)}{managedGrant.allowed_agents.some((name) => !agentNames.includes(name)) && <p className="web-auth-hint">旧授权中包含当前不属于内置或全局范围的 Agent，保存时会清除这些条目。</p>}</div> : <p className="web-auth-hint">暂无可授权的内置或全局 Agent。</p> : <p className="web-auth-hint">正在加载平台 Agent…</p>)}</>}
            <details className="web-auth-model-scope">
              <summary><span>授权模型</span><span className="web-auth-model-count">已选 {selectedModelCount(managedGrant.allowed_models, managedAccountIsAdmin)} / {allModelScopes.length}</span></summary>
              {managedAccountIsAdmin && <p className="web-auth-hint">管理员账号默认拥有全部模型，下面的模型范围仅对普通用户生效。</p>}
              {!managedAccountIsAdmin && modelScopeControls(managedGrant.allowed_models, (models) => setManagedGrant({ ...managedGrant, allowed_models: models }))}
              {modelGroups.length ? modelGroups.map((group) => <details className="web-auth-model-group" key={group.key}>
                <summary>{group.title}<span className="web-auth-model-count">{managedAccountIsAdmin ? group.options.length : group.options.filter((option) => isModelSelected(managedGrant.allowed_models, option)).length} / {group.options.length}</span></summary>
                {managedAccountIsAdmin ? <p className="web-auth-hint">全部模型已启用</p> : modelGroupControls(group, managedGrant.allowed_models, (models) => setManagedGrant({ ...managedGrant, allowed_models: models }))}
                {group.options.map((option) => <label className="web-auth-grant-toggle" key={option.scope}><span>{option.id}</span><input type="checkbox" checked={managedAccountIsAdmin || isModelSelected(managedGrant.allowed_models, option)} disabled={managedAccountIsAdmin} onChange={(event) => setManagedGrant({ ...managedGrant, allowed_models: event.target.checked ? [...new Set([...managedGrant.allowed_models, option.scope])] : managedGrant.allowed_models.filter((scope) => scope !== option.scope) })} /></label>)}
              </details>) : <p className="web-auth-hint">暂无可授权模型，请先由管理员配置模型。</p>}
            </details>
          </fieldset>
        </div>}
      </section>}
      {embedded && !accessKeysOnly && !authorizationOnly && !configManagementOnly && account.role === "admin" && <section id="mfa" className="web-auth-section"><h2>管理员 MFA</h2><p className="web-auth-hint">为管理员登录增加验证器验证码。普通用户不受影响。</p><p className="web-auth-message" role="status">当前状态：{mfaEnabled ? "已启用" : "未启用"}</p>{mfaError && <p className="web-auth-error" role="alert">{mfaError}</p>}{mfaMessage && <p className="web-auth-message" role="status">{mfaMessage}</p>}{!mfaEnabled && !mfaEnrollment && <><label>当前密码<input type="password" value={mfaPassword} onChange={(event) => setMfaPassword(event.target.value)} autoComplete="current-password" /></label><div className="web-auth-actions"><button className="web-auth-submit" type="button" onClick={() => void beginMfaEnrollment()} disabled={mfaBusy || !mfaPassword}>启用 MFA</button></div></>}{mfaEnrollment && <div className="web-auth-mfa-enrollment"><p>验证器密钥</p><code>{mfaEnrollment.secret}</code><p>配置 URI（可复制到支持 URI 的验证器）：</p><code>{mfaEnrollment.otpauth_uri}</code><p>恢复码（仅此处显示一次）</p><div className="web-auth-mfa-recovery">{mfaEnrollment.recovery_codes.map((code) => <code key={code}>{code}</code>)}</div><label>输入验证器验证码<input value={mfaActionCode} onChange={(event) => setMfaActionCode(event.target.value)} inputMode="numeric" autoComplete="one-time-code" /></label><div className="web-auth-actions"><button className="web-auth-submit" type="button" onClick={() => void confirmMfaEnrollment()} disabled={mfaBusy || !mfaActionCode}>确认并启用</button></div></div>}{mfaEnabled && <div className="web-auth-mfa-disable"><label>当前密码<input type="password" value={mfaPassword} onChange={(event) => setMfaPassword(event.target.value)} autoComplete="current-password" /></label><label>验证器验证码<input value={mfaActionCode} onChange={(event) => setMfaActionCode(event.target.value)} inputMode="numeric" autoComplete="one-time-code" /></label><div className="web-auth-actions"><button className="web-auth-danger" type="button" onClick={() => void disableMfa()} disabled={mfaBusy || !mfaPassword || !mfaActionCode}>停用 MFA</button></div></div>}</section>}
      {embedded && configManagementOnly && account.role === "admin" && <section id="smtp" className="web-auth-section"><h2>邮件服务（SMTP）</h2><p className="web-auth-hint">管理员可查看并复制 SMTP 授权码。授权码仅对管理员设置页返回。</p><label>SMTP 主机<input value={smtp.host} onChange={(event) => setSmtp({ ...smtp, host: event.target.value })} placeholder="smtp.163.com" /></label><label>端口<input type="number" min={1} max={65535} value={smtp.port} onChange={(event) => setSmtp({ ...smtp, port: Number(event.target.value) })} /></label><label>TLS 模式<select value={smtp.tls} onChange={(event) => setSmtp({ ...smtp, tls: event.target.value as WebSmtpSettings["tls"] })}><option value="implicit">Implicit TLS</option><option value="starttls">STARTTLS</option><option value="none">无</option></select></label><label>发件人邮箱<input type="email" value={smtp.from_address} onChange={(event) => setSmtp({ ...smtp, from_address: event.target.value })} /></label><label>SMTP 用户名<input value={smtp.username} onChange={(event) => setSmtp({ ...smtp, username: event.target.value })} /></label><label>SMTP 授权码<div className="web-auth-smtp-secret"><input type={smtpPasswordVisible ? "text" : "password"} value={smtpPassword} onChange={(event) => setSmtpPassword(event.target.value)} autoComplete="new-password" /><button className="web-auth-secondary web-auth-smtp-secret-action" type="button" onClick={() => setSmtpPasswordVisible((visible) => !visible)} aria-label={smtpPasswordVisible ? "隐藏 SMTP 授权码" : "显示 SMTP 授权码"} title={smtpPasswordVisible ? "隐藏授权码" : "显示授权码"}>{smtpPasswordVisible ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}</button><button className="web-auth-secondary web-auth-smtp-secret-action" type="button" onClick={() => void copySmtpPassword()} disabled={!smtpPassword} aria-label="复制 SMTP 授权码" title="复制授权码"><Copy size={16} aria-hidden="true" /></button></div></label>{smtpMessage && <p className={smtpMessageKind === "error" ? "web-auth-error" : "web-auth-message"}>{smtpMessage}</p>}<div className="web-auth-actions"><button className="web-auth-submit" type="button" onClick={() => void saveSmtp()} disabled={smtpBusy}>保存 SMTP 配置</button><button className="web-auth-secondary" type="button" onClick={() => void testSmtp()} disabled={smtpBusy || !smtpPassword.trim()}>测试连接</button></div></section>}
    </section></main>
  );
  return (
    <main className="web-auth-page">
      <section className="web-auth-panel" aria-labelledby="web-auth-title">
        <h1 id="web-auth-title">HyperAgent Web</h1>
        <p className="web-auth-subtitle">{mode === "login" ? "登录管理空间" : mode === "mfa" ? "完成管理员 MFA 验证" : "创建管理空间账号"}</p>
        {mode !== "mfa" && <div className="web-auth-tabs" role="tablist" aria-label="认证方式">
          <button type="button" className={mode === "login" ? "selected" : ""} onClick={() => { setMode("login"); setError(null); setMessage(null); setPasswordConfirm(""); }} aria-selected={mode === "login"}>登录</button>
          <button type="button" className={mode === "register" ? "selected" : ""} onClick={() => { setMode("register"); setError(null); setMessage(null); }} aria-selected={mode === "register"}>注册</button>
        </div>}
        <form onSubmit={(event) => void submit(event)}>
          {mode === "mfa" ? <>
            <p className="web-auth-hint">账号：{login}。验证码每 30 秒更新一次；恢复码只能使用一次。</p>
            <label>验证器验证码或恢复码<input value={mfaCode} onChange={(event) => setMfaCode(event.target.value)} autoComplete="one-time-code" inputMode="numeric" required minLength={6} maxLength={32} /></label>
          </> : <>
            <label>登录名<input value={login} onChange={(event) => setLogin(event.target.value)} autoComplete="username" required maxLength={64} /></label>
          {mode === "register" && <>
            <label>邮箱<input type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" required maxLength={254} /></label>
            <label>显示名称<input value={displayName} onChange={(event) => setDisplayName(event.target.value)} autoComplete="name" required maxLength={120} /></label>
            <label>邀请码<input value={inviteCode} onChange={(event) => setInviteCode(event.target.value)} autoComplete="off" required maxLength={32} /></label>
            {mode === "register" && <p className="web-auth-hint web-auth-invite-hint">{t("auth.invitationCodeHelp")} <a href="mailto:zhangyuesheng@hydrocoder.com">zhangyuesheng@hydrocoder.com</a></p>}
          </>}
          <label>密码<div className="web-auth-password-field"><input type={passwordVisible ? "text" : "password"} value={password} onChange={(event) => setPassword(event.target.value)} autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={mode === "login" ? 1 : 12} maxLength={128} /><button type="button" className="web-auth-password-toggle" onClick={() => setPasswordVisible((visible) => !visible)} aria-label={passwordVisible ? "隐藏密码" : "显示密码"} aria-pressed={passwordVisible}>{passwordVisible ? "隐藏" : "显示"}</button></div>{mode === "register" && <span className="web-auth-hint">请使用 12–128 个字符；密码以密文显示，不会只允许一个字符。</span>}</label>
          {mode === "register" && <label>确认密码<div className="web-auth-password-field"><input type={passwordVisible ? "text" : "password"} value={passwordConfirm} onChange={(event) => setPasswordConfirm(event.target.value)} autoComplete="new-password" required minLength={12} maxLength={128} aria-invalid={passwordConfirm.length > 0 && password !== passwordConfirm} /></div>{passwordConfirm.length > 0 && password !== passwordConfirm && <span className="web-auth-error">两次输入的密码不一致。</span>}</label>}
          </>}
          {message && <p className="web-auth-notice" role="status">{message}</p>}
          {error && <p className="web-auth-notice web-auth-error-notice" role="alert">{error}</p>}
          <button className="web-auth-submit" type="submit" disabled={busy}>{busy ? "处理中…" : mode === "mfa" ? "验证并登录" : mode === "login" ? "登录" : "提交注册"}</button>
        </form>
        {mode === "login" && <>
          <div className="web-auth-recovery-actions"><a className="settings-inline-link" href="#/forgot-password">忘记密码？</a></div>
          <div className="web-auth-demo-credentials" aria-label="演示账号">
            <span>演示用户名 <strong><code>demouser</code></strong></span>
            <span>演示密码 <strong><code>Demouser@123</code></strong></span>
          </div>
        </>}
        {mode === "register" && <p className="web-auth-hint">{t("auth.registrationEmailNotice")}</p>}
      </section>
    </main>
  );
}
