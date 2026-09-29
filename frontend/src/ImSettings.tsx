import { useEffect, useState, type FormEvent } from "react";
import { Check, ChevronDown, ChevronRight, Plus, Trash2 } from "lucide-react";
import { api, ApiError, type ImFeishuChannel, type ImFeishuChannelInput, type ImChannelStatus } from "./api";
import { useI18n, type MessageKey } from "./i18n";
import "./ImSettings.css";

type ChannelEditorProps = {
  channel?: ImFeishuChannel;
  expanded?: boolean;
  onToggle?: () => void;
  onCancel?: () => void;
  onSaved: (channelId: string | null, input: ImFeishuChannelInput) => Promise<ImFeishuChannel>;
  onEnabledChange?: (channelId: string, enabled: boolean) => Promise<ImFeishuChannel>;
  onDelete?: (channel: ImFeishuChannel) => Promise<void>;
};

const STATUS_LABEL: Record<ImChannelStatus, MessageKey> = {
  disabled: "settings.imStatusDisabled",
  missing_credentials: "settings.imStatusMissingCredentials",
  starting: "settings.imStatusStarting",
  connecting: "settings.imStatusConnecting",
  running: "settings.imStatusRunning",
  reconnecting: "settings.imStatusReconnecting",
  error: "settings.imStatusError",
};

function ChannelEditor({ channel, expanded = !channel, onToggle, onCancel, onSaved, onEnabledChange, onDelete }: ChannelEditorProps) {
  const { t } = useI18n();
  const [name, setName] = useState(channel?.name || "");
  const [appId, setAppId] = useState(channel?.app_id || "");
  const [appSecret, setAppSecret] = useState("");
  const [verificationToken, setVerificationToken] = useState("");
  const [encryptKey, setEncryptKey] = useState("");
  const [enabled, setEnabled] = useState(channel?.enabled || false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    setName(channel?.name || "");
    setAppId(channel?.app_id || "");
    setAppSecret("");
    setVerificationToken("");
    setEncryptKey("");
    setEnabled(channel?.enabled || false);
    setError(null);
    setSaved(false);
  }, [channel?.channel_id, channel?.name, channel?.app_id, channel?.enabled, channel?.app_secret_configured]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const input: ImFeishuChannelInput = {
        name: name.trim(),
        app_id: appId.trim(),
        app_secret: appSecret,
        enabled,
      };
      if (verificationToken.trim()) input.verification_token = verificationToken.trim();
      if (encryptKey.trim()) input.encrypt_key = encryptKey.trim();
      await onSaved(channel?.channel_id || null, input);
      setAppSecret("");
      setSaved(true);
    } catch (reason) {
      const apiError = reason instanceof ApiError ? reason : null;
      setError(apiError?.code === "im_credentials_required"
        ? t("settings.imCredentialsRequired")
        : apiError?.message || t("settings.imSaveError"));
    } finally {
      setSaving(false);
    }
  }

  async function remove() {
    if (!channel || !onDelete) return;
    if (!window.confirm(t("settings.imDeleteConfirm", { name: channel.name }))) return;
    setSaving(true);
    setError(null);
    try {
      await onDelete(channel);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("settings.imSaveError"));
    } finally {
      setSaving(false);
    }
  }

  async function toggleEnabled() {
    const nextEnabled = !enabled;
    if (!channel || !onEnabledChange) {
      setEnabled(nextEnabled);
      return;
    }
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const updated = await onEnabledChange(channel.channel_id, nextEnabled);
      setEnabled(updated.enabled);
    } catch (reason) {
      const apiError = reason instanceof ApiError ? reason : null;
      setError(apiError?.code === "im_credentials_required"
        ? t("settings.imCredentialsRequired")
        : apiError?.message || t("settings.imSaveError"));
    } finally {
      setSaving(false);
    }
  }

  return <form className={`im-channel-editor${expanded ? " is-expanded" : ""}`} onSubmit={(event) => void submit(event)}>
    {channel ? <button
      type="button"
      className="im-channel-summary"
      onClick={onToggle}
      aria-expanded={expanded}
      aria-label={t(expanded ? "settings.imCollapseChannel" : "settings.imExpandChannel", { name: channel.name })}
    >
      {expanded ? <ChevronDown size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
      <span className="im-channel-editor-header">
        <span>
          <strong>{channel.name}</strong>
        </span>
        <span className={`im-channel-status status-${channel.status}`} role="status">
          {t(STATUS_LABEL[channel.status])}
        </span>
      </span>
    </button> : <header className="im-channel-editor-header">
      <div>
        <h3>{t("settings.imFeishuBot")}</h3>
      </div>
    </header>}
    {expanded && <>
      <div className="im-channel-fields">
        <label>{t("settings.imName")}
          <input value={name} onChange={(event) => setName(event.target.value)} maxLength={80} required disabled={saving} />
        </label>
        <label>{t("settings.imAppId")}
          <input value={appId} onChange={(event) => setAppId(event.target.value)} maxLength={256} autoComplete="off" required disabled={saving} />
        </label>
        <label>{t("settings.imAppSecret")}
          <input type="password" value={appSecret} onChange={(event) => setAppSecret(event.target.value)} maxLength={2048} autoComplete="new-password" placeholder={channel?.app_secret_configured ? t("settings.imSecretReplacePlaceholder") : t("settings.imSecretPlaceholder")} disabled={saving} />
          <small>{channel?.app_secret_configured ? t("settings.imSecretKeepHint") : t("settings.imSecretHint")}</small>
        </label>
        <label>{t("settings.imVerificationToken")}
          <input type="password" value={verificationToken} onChange={(event) => setVerificationToken(event.target.value)} maxLength={2048} autoComplete="new-password" placeholder={channel?.verification_token_configured ? t("settings.imSecretReplacePlaceholder") : t("settings.imVerificationTokenPlaceholder")} disabled={saving} />
          <small>{t("settings.imVerificationTokenHint")}</small>
        </label>
        <label>{t("settings.imEncryptKey")}
          <input type="password" value={encryptKey} onChange={(event) => setEncryptKey(event.target.value)} maxLength={2048} autoComplete="new-password" placeholder={channel?.encrypt_key_configured ? t("settings.imSecretReplacePlaceholder") : t("settings.imEncryptKeyPlaceholder")} disabled={saving} />
          <small>{t("settings.imEncryptKeyHint")}</small>
        </label>
      </div>
      <div className="im-channel-controls">
        <div className="im-channel-enable">
          <div><strong>{t("settings.imEnabled")}</strong><small>{t("settings.imEnabledHint")}</small></div>
          <button type="button" className={`settings-toggle${enabled ? " enabled" : ""}`} role="switch" aria-checked={enabled} aria-label={t("settings.imEnabled")} onClick={() => void toggleEnabled()} disabled={saving}><span /></button>
        </div>
        {channel && <span className="im-channel-meta">
          {t("settings.imCredentialStatus", { status: channel.app_secret_configured ? t("settings.imConfigured") : t("settings.imNotConfigured") })}
          {` · ${t("settings.imDiscoveredEndpoints", { count: channel.discovered_endpoint_count })}`}
          {channel.health?.consecutive_failures ? ` · ${channel.health.consecutive_failures} failures` : ""}
        </span>}
      </div>
      {channel?.status_error && <p className="im-channel-error" role="status">{channel.status_error}</p>}
      {error && <div className="form-error" role="alert">{error}</div>}
      {saved && <p className="im-channel-saved" role="status"><Check size={14} aria-hidden="true" />{t("settings.imSaved")}</p>}
      <footer className="settings-save-footer im-channel-footer">
        {channel && <button type="button" className="danger-text im-channel-delete" onClick={() => void remove()} disabled={saving}><Trash2 size={14} aria-hidden="true" />{t("settings.imDelete")}</button>}
        {!channel && onCancel && <button type="button" className="im-channel-cancel" onClick={onCancel} disabled={saving}>{t("settings.imCancel")}</button>}
        <button className="primary" disabled={saving || !name.trim() || !appId.trim()}>{saving ? t("common.saving") : t("settings.imSave")}</button>
      </footer>
    </>}
  </form>;
}

export function ImSettings() {
  const { t } = useI18n();
  const [channels, setChannels] = useState<ImFeishuChannel[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [expandedChannelId, setExpandedChannelId] = useState<string | null>(null);
  const [persistBindings, setPersistBindings] = useState(false);
  const [persistBindingsLoading, setPersistBindingsLoading] = useState(true);
  const [persistBindingsSaving, setPersistBindingsSaving] = useState(false);

  async function refresh(showLoading = true) {
    if (showLoading) setLoading(true);
    if (showLoading) setError(null);
    try {
      const result = await api.imChannels();
      setChannels(result.channels);
    } catch (reason) {
      if (showLoading) setError(reason instanceof Error ? reason.message : t("settings.imLoadError"));
    } finally {
      if (showLoading) setLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { void refresh(false); }, 5_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    let disposed = false;
    setPersistBindingsLoading(true);
    void api.applicationSettings()
      .then((settings) => { if (!disposed) setPersistBindings(Boolean(settings.persist_im_bindings)); })
      .catch((reason) => { if (!disposed) setError(reason instanceof Error ? reason.message : t("settings.imLoadError")); })
      .finally(() => { if (!disposed) setPersistBindingsLoading(false); });
    return () => { disposed = true; };
  }, []);

  async function savePersistBindings(enabled: boolean) {
    setPersistBindingsSaving(true);
    setError(null);
    try {
      const saved = await api.saveApplicationSettings({ persist_im_bindings: enabled });
      setPersistBindings(Boolean(saved.persist_im_bindings));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : t("settings.imSaveError"));
    } finally {
      setPersistBindingsSaving(false);
    }
  }

  async function save(channelId: string | null, input: ImFeishuChannelInput) {
    const saved = await api.saveImFeishuChannel(channelId, input);
    setChannels((current) => channelId
      ? current.map((item) => item.channel_id === channelId ? saved : item)
      : [...current, saved]);
    setCreating(false);
    setExpandedChannelId(saved.channel_id);
    return saved;
  }

  async function toggleEnabled(channelId: string, enabled: boolean) {
    const updated = await api.setImFeishuChannelEnabled(channelId, enabled);
    setChannels((current) => current.map((item) => item.channel_id === channelId ? updated : item));
    return updated;
  }

  async function remove(channel: ImFeishuChannel) {
    await api.deleteImFeishuChannel(channel.channel_id);
    setChannels((current) => current.filter((item) => item.channel_id !== channel.channel_id));
    setExpandedChannelId((current) => current === channel.channel_id ? null : current);
  }

  return <section className="settings-page im-settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{t("settings.runtime")}</span><h1>{t("settings.im")}</h1><p>{t("settings.imDescription")}</p><p className="web-settings-section-description">{t("settings.imDeferredProviders")}</p></div></header>
    <div className="web-settings-form im-settings-form">
      <section className="appearance-section web-settings-section" aria-labelledby="im-feishu-heading">
        <div className="im-section-heading">
          <div><h2 id="im-feishu-heading">{t("settings.imFeishuChannels")}</h2><p className="web-settings-section-description">{t("settings.imFeishuSetupHint")}</p></div>
          <button type="button" className="im-add-channel" onClick={() => { setCreating(true); setExpandedChannelId(null); }} disabled={loading || creating}><Plus size={16} aria-hidden="true" />{t("settings.imAddFeishu")}</button>
        </div>
        <aside className="im-trust-warning" role="note" aria-label={t("settings.imTrustTitle")}>
          <strong>{t("settings.imTrustTitle")}</strong>
          <p>{t("settings.imTrustWarning")}</p>
        </aside>
        <div className="im-channel-persistence">
          <div><strong>{t("settings.imPersistBindings")}</strong><small>{t("settings.imPersistBindingsHint")}</small></div>
          <button type="button" className={`settings-toggle${persistBindings ? " enabled" : ""}`} role="switch" aria-checked={persistBindings} aria-label={t("settings.imPersistBindings")} onClick={() => void savePersistBindings(!persistBindings)} disabled={persistBindingsLoading || persistBindingsSaving}><span /></button>
        </div>
        {error && <div className="form-error" role="alert">{error}</div>}
        {loading ? <p className="environment-status">{t("common.loading")}</p> : <div className="im-channel-list">
          {creating && <ChannelEditor key="new-feishu-channel" expanded onCancel={() => setCreating(false)} onSaved={save} />}
          {channels.map((channel) => <ChannelEditor key={channel.channel_id} channel={channel} expanded={expandedChannelId === channel.channel_id} onToggle={() => setExpandedChannelId((current) => current === channel.channel_id ? null : channel.channel_id)} onSaved={save} onEnabledChange={toggleEnabled} onDelete={remove} />)}
          {!channels.length && !creating && <p className="environment-status">{t("settings.imEmpty")}</p>}
        </div>}
      </section>
    </div>
  </section>;
}
