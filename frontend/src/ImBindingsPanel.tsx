import { useCallback, useEffect, useRef, useState } from "react";
import { Link, Link2Off, RefreshCw, Unlink, X } from "lucide-react";
import { api, type ImBinding, type ImDeliveryReceipt, type ImDiscoveredEndpoint, type ImEndpoint, type Run } from "./api";
import { useI18n } from "./i18n";

type ImBindingsPanelProps = {
  conversationId: string;
  canBind: boolean;
  bindings: ImBinding[];
  run?: Run | null;
  onBindingsChanged: (conversationId: string) => Promise<void>;
};

function providerLabel(endpoint: ImEndpoint, t: ReturnType<typeof useI18n>["t"]) {
  return t(endpoint.provider === "feishu" ? "chat.imProviderFeishu" : endpoint.provider === "dingtalk" ? "chat.imProviderDingtalk" : "chat.imProviderWecom");
}

function subjectLabel(endpoint: ImEndpoint, t: ReturnType<typeof useI18n>["t"]) {
  return t(endpoint.subject_type === "direct" ? "chat.imSubjectDirect" : "chat.imSubjectGroup");
}

function channelLabel(endpoint: ImEndpoint) {
  return endpoint.channel_name || endpoint.channel_id;
}

function endpointName(endpoint: ImEndpoint) {
  return endpoint.display_name || endpoint.subject_id;
}

function endpointKey(endpoint: ImEndpoint) {
  const encode = (value: string) => JSON.stringify(value).replace(/[\u007f-\uffff]/g, (character) =>
    `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
  return `[${[endpoint.provider, endpoint.channel_id, endpoint.subject_type, endpoint.subject_id].map(encode).join(",")}]`;
}

export function ImBindingsPanel({ conversationId, canBind, bindings, run = null, onBindingsChanged }: ImBindingsPanelProps) {
  const { t } = useI18n();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [endpoints, setEndpoints] = useState<ImDiscoveredEndpoint[]>([]);
  const [loadingEndpoints, setLoadingEndpoints] = useState(false);
  const [busyEndpointKey, setBusyEndpointKey] = useState<string | null>(null);
  const [busyAll, setBusyAll] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<ImDeliveryReceipt[]>([]);
  const endpointRequestRef = useRef(0);
  const bindingsIdentity = bindings.map((binding) => endpointKey(binding.endpoint)).join("|");

  const loadEndpoints = useCallback(async () => {
    const requestId = ++endpointRequestRef.current;
    setLoadingEndpoints(true);
    try {
      const result = await api.imEndpoints();
      if (requestId === endpointRequestRef.current) setEndpoints(result.endpoints);
    } catch (loadError) {
      if (requestId === endpointRequestRef.current) setError((loadError as Error).message);
    } finally {
      if (requestId === endpointRequestRef.current) setLoadingEndpoints(false);
    }
  }, []);

  useEffect(() => {
    setError(null);
    setNotice(null);
    if (!bindingsIdentity) {
      setEndpoints([]);
      return () => { endpointRequestRef.current += 1; };
    }
    void loadEndpoints();
    return () => { endpointRequestRef.current += 1; };
  }, [conversationId, bindingsIdentity, loadEndpoints]);

  useEffect(() => {
    let active = true;
    let timer: number | null = null;
    const runId = run?.id;
    const runIsActive = Boolean(run && ["queued", "resolving", "running", "waiting_approval", "resuming"].includes(run.status));
    if (!runId) {
      setDeliveries([]);
      return;
    }
    const load = async () => {
      try {
        const result = await api.imRunDeliveries(runId);
        if (active) setDeliveries(result.deliveries.filter((receipt) => receipt.conversation_id === conversationId));
      } catch (deliveryError) {
        if (active) setError((deliveryError as Error).message);
      } finally {
        if (active && runIsActive) timer = window.setTimeout(() => void load(), 1200);
      }
    };
    void load();
    return () => {
      active = false;
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [conversationId, run?.id, run?.status]);

  async function refreshConversation() {
    try {
      await onBindingsChanged(conversationId);
    } catch (refreshError) {
      setError((refreshError as Error).message);
    }
  }

  async function bindEndpoint(endpoint: ImDiscoveredEndpoint) {
    if (!canBind || endpoint.binding || busyEndpointKey || busyAll) return;
    setBusyEndpointKey(endpoint.endpoint_key);
    setError(null);
    setNotice(null);
    try {
      const result = await api.bindImEndpoint(conversationId, endpoint.endpoint_key);
      if (result.join_status === "failed") {
        setNotice(t("chat.imJoinDeliveryFailed", { error: result.error || t("chat.imUnknownDeliveryError") }));
      } else if (result.join_status === "skipped_unbound") {
        setNotice(t("chat.imEndpointUnboundDuringJoin"));
      }
      setPickerOpen(false);
      await Promise.all([loadEndpoints(), refreshConversation()]);
    } catch (bindError) {
      setError((bindError as Error).message);
    } finally {
      setBusyEndpointKey(null);
    }
  }

  async function unbindEndpoint(endpointKey: string) {
    if (busyEndpointKey || busyAll) return;
    setBusyEndpointKey(endpointKey);
    setError(null);
    setNotice(null);
    try {
      await api.unbindImEndpoint(conversationId, endpointKey);
      await Promise.all([loadEndpoints(), refreshConversation()]);
    } catch (unbindError) {
      setError((unbindError as Error).message);
    } finally {
      setBusyEndpointKey(null);
    }
  }

  async function unbindAll() {
    if (busyEndpointKey || busyAll) return;
    setBusyAll(true);
    setError(null);
    setNotice(null);
    try {
      await api.unbindImEndpoint(conversationId);
      await Promise.all([loadEndpoints(), refreshConversation()]);
    } catch (unbindError) {
      setError((unbindError as Error).message);
    } finally {
      setBusyAll(false);
    }
  }

  async function retryJoin(endpointKey: string) {
    if (busyEndpointKey || busyAll) return;
    setBusyEndpointKey(endpointKey);
    setError(null);
    setNotice(null);
    try {
      const result = await api.retryImJoin(conversationId, endpointKey);
      if (result.join_status === "failed") {
        setNotice(t("chat.imJoinDeliveryFailed", { error: result.error || t("chat.imUnknownDeliveryError") }));
      }
      await loadEndpoints();
    } catch (retryError) {
      setError((retryError as Error).message);
    } finally {
      setBusyEndpointKey(null);
    }
  }

  const currentKeys = new Set(bindings.map((binding) => endpointKey(binding.endpoint)));
  const candidates = endpoints.filter((endpoint) => !currentKeys.has(endpoint.endpoint_key));
  const latestDeliveries = new Map<string, ImDeliveryReceipt>();
  for (const receipt of deliveries) latestDeliveries.set(receipt.endpoint_key, receipt);

  return <section className="conversation-im-bindings" aria-label={t("chat.imBindings")} data-im-bindings-panel={conversationId} tabIndex={-1}>
    <div className="conversation-im-bindings-summary">
      <div className="conversation-im-bindings-status">
        <span className="conversation-im-bindings-label">{t("chat.imBindings")}</span>
        {bindings.length === 0
          ? <span className="conversation-im-bindings-empty">{t("chat.imNotConnected")}</span>
          : <span className="conversation-im-bindings-count">{bindings.length === 1 ? t("chat.imEndpointSingle") : t("chat.imEndpointCount", { count: bindings.length })}</span>}
      </div>
      <div className="conversation-im-bindings-actions">
        {bindings.length > 1 && <button type="button" className="im-binding-button im-unbind-all" onClick={() => void unbindAll()} disabled={busyAll || Boolean(busyEndpointKey)}>
          <Link2Off size={14} aria-hidden="true" />{t("chat.imUnbindAll")}
        </button>}
        {canBind && <button type="button" className="im-binding-button" onClick={() => { setPickerOpen((open) => !open); setError(null); setNotice(null); if (!pickerOpen) void loadEndpoints(); }} disabled={busyAll || Boolean(busyEndpointKey)} aria-expanded={pickerOpen}>
          <Link size={14} aria-hidden="true" />{t("chat.imBindEndpoint")}
        </button>}
      </div>
    </div>
    {bindings.length > 0 && <ul className="conversation-im-binding-list">{bindings.map((binding) => {
      const bindingKey = endpointKey(binding.endpoint);
      const discovered = endpoints.find((candidate) => candidate.endpoint_key === bindingKey);
      return <li key={bindingKey}>
        <div className="conversation-im-binding-description">
          <span className="conversation-im-binding-name">{endpointName(binding.endpoint)}</span>
          <span className="conversation-im-provider">{providerLabel(binding.endpoint, t)} · {channelLabel(binding.endpoint)} · {subjectLabel(binding.endpoint, t)}</span>
        </div>
        <span className={`conversation-im-state ${binding.state}`}>{binding.state === "active" ? t("chat.imActive") : t("chat.imJoining")}</span>
        {discovered?.join_error && <span className="conversation-im-join-error" role="status">{t("chat.imJoinDeliveryFailed", { error: discovered.join_error })}</span>}
        {discovered?.join_error && <button type="button" className="im-binding-button" onClick={() => void retryJoin(bindingKey)} disabled={busyAll || Boolean(busyEndpointKey)}>
          <RefreshCw size={14} aria-hidden="true" />{t("chat.imRetryJoin")}
        </button>}
        <button type="button" className="im-binding-button im-unbind-button" onClick={() => void unbindEndpoint(bindingKey)} disabled={busyAll || Boolean(busyEndpointKey)} aria-label={t("chat.imUnbindEndpointFor", { name: endpointName(binding.endpoint) })}>
          <Unlink size={14} aria-hidden="true" />{t("chat.imUnbindEndpoint")}
        </button>
      </li>;
    })}</ul>}
    {latestDeliveries.size > 0 && <div className="conversation-im-deliveries" aria-label={t("chat.imRecentDeliveryStatus")}>
      <span className="conversation-im-bindings-label">{t("chat.imRecentDeliveryStatus")}</span>
      <ul>{[...latestDeliveries.entries()].map(([key, receipt]) => {
        const endpoint = bindings.find((binding) => endpointKey(binding.endpoint) === key)?.endpoint
          || endpoints.find((candidate) => candidate.endpoint_key === key)?.endpoint;
        const name = endpoint ? endpointName(endpoint) : t("chat.imUnknownEndpoint");
        const kind = t(receipt.kind === "message.accepted" ? "chat.imDeliverySourceMessage"
          : receipt.kind === "assistant_delta" ? "chat.imDeliveryAssistantReply"
            : receipt.kind === "approval_required" ? "chat.imDeliveryApproval"
              : receipt.kind === "completed" ? "chat.imDeliveryRunCompleted"
                : receipt.kind === "error" ? "chat.imDeliveryRunFailed"
                  : receipt.kind === "cancelled" ? "chat.imDeliveryRunCancelled"
                    : "chat.imDeliveryOther");
        return <li key={key}>
          <span>{name}</span>
          <span className="conversation-im-provider">{kind}</span>
          <span className={`conversation-im-delivery-status ${receipt.status}`}>{t(receipt.status === "delivered" ? "chat.imDeliveryDelivered" : receipt.status === "failed" ? "chat.imDeliveryFailed" : "chat.imDeliverySkipped")}</span>
          {receipt.error && <span className="conversation-im-join-error">{receipt.error}</span>}
        </li>;
      })}</ul>
    </div>}
    {error && <p className="conversation-im-feedback error" role="alert">{error}</p>}
    {notice && <p className="conversation-im-feedback" role="status">{notice}</p>}
    {pickerOpen && <div className="im-endpoint-picker" role="region" aria-label={t("chat.imAvailableEndpoints")}>
      <div className="im-endpoint-picker-heading">
        <strong>{t("chat.imAvailableEndpoints")}</strong>
        <div className="conversation-im-bindings-actions">
          <button type="button" className="im-binding-icon-button" onClick={() => void loadEndpoints()} disabled={loadingEndpoints || Boolean(busyEndpointKey)} title={t("chat.imRefreshEndpoints")} aria-label={t("chat.imRefreshEndpoints")}><RefreshCw size={15} aria-hidden="true" /></button>
          <button type="button" className="im-binding-icon-button" onClick={() => setPickerOpen(false)} title={t("common.close")} aria-label={t("common.close")}><X size={15} aria-hidden="true" /></button>
        </div>
      </div>
      {loadingEndpoints && <p className="im-endpoint-picker-empty" role="status">{t("common.loading")}</p>}
      {!loadingEndpoints && candidates.length === 0 && <p className="im-endpoint-picker-empty">{endpoints.length === 0 ? t("chat.imNoDiscoveredEndpoints") : t("chat.imNoUnboundEndpoints")}</p>}
      {!loadingEndpoints && candidates.length > 0 && <ul className="im-endpoint-options">{candidates.map((candidate) => {
        const boundElsewhere = candidate.binding !== null;
        const boundLocation = candidate.binding_conversation_title || candidate.binding?.conversation_id || "";
        return <li key={candidate.endpoint_key}>
          <div className="im-endpoint-option-description">
            <span className="conversation-im-binding-name">{endpointName(candidate.endpoint)}</span>
            <span className="conversation-im-provider">{providerLabel(candidate.endpoint, t)} · {channelLabel(candidate.endpoint)} · {subjectLabel(candidate.endpoint, t)}</span>
            {boundElsewhere && <span className="im-endpoint-bound-location">{t("chat.imEndpointBoundTo", { name: boundLocation })}</span>}
          </div>
          <button type="button" className="im-binding-button" onClick={() => void bindEndpoint(candidate)} disabled={!canBind || boundElsewhere || Boolean(busyEndpointKey) || busyAll}>
            <Link size={14} aria-hidden="true" />{boundElsewhere ? t("chat.imAlreadyBound") : busyEndpointKey === candidate.endpoint_key ? t("chat.imBinding") : t("chat.imBind")}
          </button>
        </li>;
      })}</ul>}
    </div>}
  </section>;
}
