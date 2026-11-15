import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, ChevronDown, ChevronUp, Copy, Eye, EyeOff, Trash2 } from "lucide-react";
import { api, type RuntimeEventConnectionStatus, type WebAccount, type WebBillingAccount, type WebBillingPaymentOrder, type WebBillingTransaction, type WebGrant } from "./api";
import { useI18n } from "./i18n";
import { subscribeRuntimeEvents, subscribeRuntimeEventStatus } from "./runtime-events";

const ENABLE_TOP_UP_STATUS_POLLING = false;

function amount(units: number): string {
  return `¥${(units / 100_000_000).toFixed(2)}`;
}

function transactionDetails(item: WebBillingTransaction, t: ReturnType<typeof useI18n>["t"], formatNumber: ReturnType<typeof useI18n>["formatNumber"]): string {
  if (item.kind === "adjustment") return item.note;
  const subscription = item.subscription_amount_units ?? 0;
  const balanceCharge = Math.max(-item.amount_units, 0);
  const unpaid = item.unpaid_amount_units ?? 0;
  if (item.input_tokens === null || item.output_tokens === null) {
    return t("settings.billingLegacyTransaction", {
      note: item.note, tokens: formatNumber(item.tokens), subscription: amount(subscription), balance: amount(balanceCharge),
      unpaid: unpaid ? t("settings.billingUnpaidSuffix", { amount: amount(unpaid) }) : "",
    });
  }
  return t("settings.billingTransactionDetail", {
    note: item.note, inputTokens: formatNumber(item.input_tokens), inputAmount: amount(item.input_amount_units ?? 0),
    outputTokens: formatNumber(item.output_tokens), outputAmount: amount(item.output_amount_units ?? 0),
    subscription: amount(subscription), balance: amount(balanceCharge),
    unpaid: unpaid ? t("settings.billingUnpaidSuffix", { amount: amount(unpaid) }) : "",
  });
}

function BillingSummary({ billing, t }: { billing: WebBillingAccount; t: ReturnType<typeof useI18n>["t"] }) {
  return <>
    <div className="web-auth-summary">
      <div><span>{t("settings.billingBalance")}</span><strong>{amount(billing.balance_units)}</strong></div>
      {(billing.debt_units ?? 0) > 0 && <div><span>{t("settings.billingUnpaid")}</span><strong>{amount(billing.debt_units ?? 0)}</strong></div>}
      <div><span>{t("settings.billingMonthUsedQuota")}</span><strong>{amount(billing.monthly_subscription?.used_units ?? 0)} / {amount((billing.monthly_subscription?.quota_fen ?? 0) * 1_000_000)}</strong></div>
      <div><span>{t("settings.billingSubscriptionRemaining")}</span><strong>{amount(billing.monthly_subscription?.remaining_units ?? 0)}</strong></div>
      <div><span>{t("settings.billingInputPrice")}</span><strong>{billing.input_price_fen_per_million ? `¥${(billing.input_price_fen_per_million / 100).toFixed(2)}` : t("settings.billingNotEnabled")}</strong></div>
      <div><span>{t("settings.billingOutputPrice")}</span><strong>{billing.output_price_fen_per_million ? `¥${(billing.output_price_fen_per_million / 100).toFixed(2)}` : t("settings.billingNotEnabled")}</strong></div>
    </div>
    {(!billing.input_price_fen_per_million || !billing.output_price_fen_per_million) && <p className="web-auth-hint">{t("settings.billingPricesMissing")}</p>}
    <BillingHistory transactions={billing.transactions} t={t} />
  </>;
}

function BillingHistory({ transactions, t }: { transactions: WebBillingTransaction[]; t: ReturnType<typeof useI18n>["t"] }) {
  const [expanded, setExpanded] = useState(false);
  return <section className="web-billing-history">
    <button className="web-billing-history-toggle" type="button" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
      <span>{t("settings.billingHistory", { count: transactions.length })}</span>{expanded ? <ChevronUp size={16} aria-hidden="true" /> : <ChevronDown size={16} aria-hidden="true" />}
    </button>
    {expanded && (transactions.length
      ? <div className="web-auth-billing-list">{transactions.map((item) => <BillingRow key={item.id} item={item} t={t} />)}</div>
      : <p className="web-auth-hint">{t("settings.billingHistoryEmpty")}</p>)}
  </section>;
}

function BillingRow({ item, t }: { item: WebBillingTransaction; t: ReturnType<typeof useI18n>["t"] }) {
  const { formatDateTime, formatNumber } = useI18n();
  return <div className="web-auth-billing-row"><div><strong>{item.kind === "usage" ? t("settings.billingModelUsage") : item.payment_order_id ? t("settings.billingTopUpTitle") : t("settings.billingBalanceAdjustment")}</strong><span>{transactionDetails(item, t, formatNumber)}</span></div><div><strong className={item.amount_units < 0 ? "web-auth-billing-debit" : "web-auth-billing-credit"}>{amount(item.amount_units)}</strong><span>{formatDateTime(item.created_at)}</span></div></div>;
}

function BillingTopUp({ billing, amountFen, onAmountChange, onCreate, busy, order, t }: {
  billing: WebBillingAccount;
  amountFen: number;
  onAmountChange: (value: number) => void;
  onCreate: () => void;
  busy: boolean;
  order: WebBillingPaymentOrder | null;
  t: ReturnType<typeof useI18n>["t"];
}) {
  const options = billing.topup_amounts_fen ?? [];
  return <section className="web-billing-topup">
    <h2>{t("settings.billingTopUpTitle")}</h2>
    {billing.topup_enabled ? <div className="web-billing-topup-controls">
      <label>{t("settings.billingTopUpAmount")}<select value={amountFen} disabled={busy || options.length === 0} onChange={(event) => onAmountChange(Number(event.target.value))}>
        {options.map((option) => <option key={option} value={option}>{amount(option * 1_000_000)}</option>)}
      </select></label>
      <button className="web-auth-submit" type="button" onClick={onCreate} disabled={busy || options.length === 0}>{busy ? t("settings.billingProcessing") : t("settings.billingCreateQr")}</button>
    </div> : <p className="web-auth-hint">{t("settings.billingTopUpUnavailable")}</p>}
    {order && <div className="web-billing-topup-order" aria-live="polite">
      {order.qr_data && order.status === "pending" && <img src={order.qr_data.startsWith("data:") ? order.qr_data : `data:image/png;base64,${order.qr_data}`} alt={t("settings.billingQrAlt")} />}
      <div><strong>{t(`settings.billingOrderStatus.${order.status}`)}</strong><span>{amount(order.amount_fen * 1_000_000)}</span></div>
      {order.status === "pending" && <p className="web-auth-hint">{t("settings.billingWaitingPayment")}</p>}
    </div>}
  </section>;
}

export function WebBillingSettings({ admin = false }: { admin?: boolean }) {
  const { t } = useI18n();
  const [inputPrice, setInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [payHydroApiKey, setPayHydroApiKey] = useState("");
  const [payHydroKeyConfigured, setPayHydroKeyConfigured] = useState(false);
  const [payHydroKeyVisible, setPayHydroKeyVisible] = useState(false);
  const [payHydroKeyCopied, setPayHydroKeyCopied] = useState(false);
  const [payHydroBaseUrl, setPayHydroBaseUrl] = useState("");
  const [payHydroSettingsAvailable, setPayHydroSettingsAvailable] = useState(true);
  const [accounts, setAccounts] = useState<WebAccount[]>([]);
  const [accountId, setAccountId] = useState("");
  const [grant, setGrant] = useState<WebGrant | null>(null);
  const [billing, setBilling] = useState<WebBillingAccount | null>(null);
  const [topUpAmountFen, setTopUpAmountFen] = useState(500);
  const [topUpOrder, setTopUpOrder] = useState<WebBillingPaymentOrder | null>(null);
  const [eventStreamStatus, setEventStreamStatus] = useState<RuntimeEventConnectionStatus>("disconnected");
  const [lastBillingSync, setLastBillingSync] = useState<Date | null>(null);
  const [quota, setQuota] = useState("0.00");
  const [adjustment, setAdjustment] = useState("");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const accountLoadVersion = useRef(0);

  async function loadAccount(id: string) {
    const requestVersion = ++accountLoadVersion.current;
    if (!id) { setGrant(null); setBilling(null); setLoading(false); return; }
    setLoading(true);
    setGrant(null);
    setBilling(null);
    setFeedback(null);
    try {
      const [authorization, accountBilling] = await Promise.all([api.webAuth.adminAuthorization(id), api.webAuth.adminAccountBilling(id)]);
      if (requestVersion !== accountLoadVersion.current) return;
      setGrant(authorization.grant);
      setBilling(accountBilling);
      setQuota(((authorization.grant.monthly_quota_fen ?? 0) / 100).toFixed(2));
    } catch (error) {
      if (requestVersion !== accountLoadVersion.current) return;
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingReadFailed") });
    } finally { if (requestVersion === accountLoadVersion.current) setLoading(false); }
  }

  useEffect(() => {
    let active = true;
    const tasks: Promise<unknown>[] = [];
    if (admin) {
      tasks.push(api.webAuth.adminBillingPrice().then((price) => {
        if (active) {
          setInputPrice((price.input_price_fen_per_million / 100).toFixed(2));
          setOutputPrice((price.output_price_fen_per_million / 100).toFixed(2));
        }
      }));
      tasks.push(api.webAuth.adminPayHydroSettings().then((settings) => {
        if (active) {
          setPayHydroApiKey(settings.api_key);
          setPayHydroKeyConfigured(settings.api_key_configured);
          setPayHydroBaseUrl(settings.base_url);
          setPayHydroSettingsAvailable(settings.managed_settings_available);
        }
      }));
      tasks.push(api.webAuth.adminAccounts().then(({ items }) => {
        if (active) { setAccounts(items); setAccountId(items[0]?.id ?? ""); }
      }));
    } else {
      tasks.push(api.webAuth.billing().then((value) => {
        if (active) {
          setBilling(value);
          setTopUpOrder(value.pending_topup_order ?? null);
          setLastBillingSync(new Date());
          const options = value.topup_amounts_fen ?? [];
          if (options.length) setTopUpAmountFen((current) => options.includes(current) ? current : options[0]);
        }
      }));
    }
    void Promise.all(tasks).catch((error: unknown) => {
      if (active) setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingReadFailed") });
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [admin]);

  useEffect(() => { if (admin) void loadAccount(accountId); }, [admin, accountId]);

  useEffect(() => {
    if (admin) return;
    let active = true;
    const unsubscribeStatus = subscribeRuntimeEventStatus(setEventStreamStatus);
    const unsubscribe = subscribeRuntimeEvents((event) => {
      // Recheck on every SSE connection/reconnection in case a billing event was
      // published while this browser was disconnected.
      if (event.kind !== "billing.updated" && event.kind !== "workspace.sync") return;
      void (async () => {
        try {
          const value = await api.webAuth.billing();
          if (!active) return;
          setBilling(value);
          setLastBillingSync(new Date());
          if (topUpOrder?.id) {
            const result = await api.webAuth.billingTopUpOrder(topUpOrder.id);
            if (!active) return;
            setTopUpOrder(result.order);
            if (result.order.status === "paid") {
              setFeedback({ kind: "success", text: t("settings.billingTopUpPaid") });
            }
          } else {
            setTopUpOrder(value.pending_topup_order ?? null);
          }
        } catch (error) {
          if (active) setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingReadFailed") });
        }
      })();
    });
    return () => { active = false; unsubscribe(); unsubscribeStatus(); };
  }, [admin, topUpOrder?.id, t]);

  useEffect(() => {
    if (!ENABLE_TOP_UP_STATUS_POLLING || !topUpOrder || topUpOrder.status !== "pending") return;
    let active = true;
    const poll = async () => {
      try {
        const result = await api.webAuth.billingTopUpOrder(topUpOrder.id);
        if (!active) return;
        setTopUpOrder(result.order);
        if (result.order.status === "paid") {
          setBilling(await api.webAuth.billing());
          setFeedback({ kind: "success", text: t("settings.billingTopUpPaid") });
        }
      } catch (error) {
        if (active) setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingTopUpQueryFailed") });
      }
    };
    const timer = window.setInterval(() => { void poll(); }, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [topUpOrder?.id, topUpOrder?.status, t]);

  async function createTopUp() {
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.createBillingTopUp(topUpAmountFen);
      setTopUpOrder(result.order);
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingTopUpCreateFailed") });
    } finally { setBusy(false); }
  }

  async function savePrices() {
    const input = Number(inputPrice);
    const output = Number(outputPrice);
    if (!Number.isFinite(input) || input <= 0 || !Number.isFinite(output) || output <= 0 || Math.abs(input * 100 - Math.round(input * 100)) > 0.000001 || Math.abs(output * 100 - Math.round(output * 100)) > 0.000001) {
      setFeedback({ kind: "error", text: t("settings.billingPriceValidation") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.saveAdminBillingPrice(Math.round(input * 100), Math.round(output * 100));
      setInputPrice((result.input_price_fen_per_million / 100).toFixed(2));
      setOutputPrice((result.output_price_fen_per_million / 100).toFixed(2));
      setFeedback({ kind: "success", text: t("settings.billingPriceSaved") });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingPriceSaveFailed") });
    } finally { setBusy(false); }
  }

  async function savePayHydroSettings(clearApiKey = false) {
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.saveAdminPayHydroSettings({
        ...(!clearApiKey && payHydroApiKey.trim() ? { api_key: payHydroApiKey.trim() } : {}),
        ...(clearApiKey ? { clear_api_key: true } : {}),
        base_url: payHydroBaseUrl.trim(),
      });
      setPayHydroApiKey(result.api_key);
      setPayHydroKeyConfigured(result.api_key_configured);
      setPayHydroKeyVisible(false);
      setPayHydroBaseUrl(result.base_url);
      setFeedback({ kind: "success", text: result.message || t("settings.billingPayHydroSaved") });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingPayHydroSaveFailed") });
    } finally { setBusy(false); }
  }

  async function copyPayHydroApiKey() {
    if (!payHydroApiKey) return;
    try {
      await navigator.clipboard.writeText(payHydroApiKey);
      setPayHydroKeyCopied(true);
      window.setTimeout(() => setPayHydroKeyCopied(false), 1500);
    } catch {
      setFeedback({ kind: "error", text: t("settings.billingPayHydroCopyFailed") });
    }
  }

  async function saveSubscription() {
    if (!grant || grant.account_id !== accountId) return;
    const yuan = Number(quota);
    if (!Number.isFinite(yuan) || yuan < 0 || Math.abs(yuan * 100 - Math.round(yuan * 100)) > 0.000001) {
      setFeedback({ kind: "error", text: t("settings.billingSubscriptionValidation") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.saveAuthorization(accountId, {
        api_enabled: grant.api_enabled, service_enabled: grant.service_enabled,
        all_agents: grant.all_agents, allowed_agents: grant.allowed_agents,
        allowed_models: grant.allowed_models,
        monthly_quota_fen: Math.round(yuan * 100), concurrency_limit: grant.concurrency_limit,
      });
      const savedQuotaFen = result.grant.monthly_quota_fen ?? Math.round(yuan * 100);
      setGrant(result.grant);
      setQuota((savedQuotaFen / 100).toFixed(2));
      setBilling((current) => {
        if (!current || current.account_id !== accountId || !current.monthly_subscription) return current;
        const quotaUnits = savedQuotaFen * 1_000_000;
        const usedUnits = current.monthly_subscription.used_units;
        const reservedUnits = current.monthly_subscription.reserved_units;
        return {
          ...current,
          monthly_subscription: {
            ...current.monthly_subscription,
            quota_fen: savedQuotaFen,
            remaining_units: Math.max(quotaUnits - usedUnits - reservedUnits, 0),
          },
        };
      });
      setFeedback({ kind: "success", text: t("settings.billingSubscriptionSaved") });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingSubscriptionSaveFailed") });
    } finally { setBusy(false); }
  }

  async function adjustBalance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const yuan = Number(adjustment);
    if (!billing || billing.account_id !== accountId || !Number.isFinite(yuan) || yuan === 0 || Math.abs(yuan * 100 - Math.round(yuan * 100)) > 0.000001 || !note.trim()) {
      setFeedback({ kind: "error", text: t("settings.billingAdjustmentValidation") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      setBilling(await api.webAuth.adjustAdminAccountBalance(accountId, Math.round(yuan * 100), note.trim()));
      setAdjustment("");
      setNote("");
      setFeedback({ kind: "success", text: t("settings.billingBalanceAdjusted") });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingBalanceAdjustFailed") });
    } finally { setBusy(false); }
  }

  return <section className="settings-page">
    <header className="settings-page-header"><div><span className="eyebrow">{admin ? t("settings.billingAdminEyebrow") : t("settings.billingUserEyebrow")}</span><h1>{admin ? t("settings.billingAdminTitle") : t("settings.billingUserTitle")}</h1><p>{admin ? t("settings.billingAdminDescription") : t("settings.billingUserDescription")}</p></div></header>
    {!admin && <p className="web-auth-hint" role="status">
      {t(`settings.billingEventStream.${eventStreamStatus}`)}
      {lastBillingSync && ` · ${t("settings.billingLastSync", { time: lastBillingSync.toLocaleTimeString() })}`}
    </p>}
    {admin && <section className="web-billing-section">
      <h2>{t("settings.billingPriceSection")}</h2>
      <p className="web-auth-hint">{t("settings.billingPriceDescription")}</p>
      <div className="context-settings-form web-billing-price-form">
        <label>{t("settings.billingInputPriceLabel")}<input aria-label={t("settings.billingInputPriceAccessible")} type="number" min="0.01" step="0.01" value={inputPrice} onChange={(event) => setInputPrice(event.target.value)} disabled={loading || busy} /></label>
        <label>{t("settings.billingOutputPriceLabel")}<input aria-label={t("settings.billingOutputPriceAccessible")} type="number" min="0.01" step="0.01" value={outputPrice} onChange={(event) => setOutputPrice(event.target.value)} disabled={loading || busy} /></label>
        <button className="primary" type="button" onClick={() => void savePrices()} disabled={loading || busy}>{t("settings.billingSavePrice")}</button>
      </div>
    </section>}
    {admin && <section className="web-billing-section">
      <h2>{t("settings.billingPayHydroSection")}</h2>
      <p className="web-auth-hint">{t("settings.billingPayHydroDescription")}</p>
      <div className="web-billing-payhydro-form">
        <label>{t("settings.billingPayHydroBaseUrl")}<input aria-label={t("settings.billingPayHydroBaseUrlAccessible")} type="url" value={payHydroBaseUrl} onChange={(event) => setPayHydroBaseUrl(event.target.value)} disabled={loading || busy || !payHydroSettingsAvailable} /></label>
        <label>{t("settings.billingPayHydroApiKey")}<div className="api-key-control has-clear-action web-billing-payhydro-key-control"><input aria-label={t("settings.billingPayHydroApiKeyAccessible")} type={payHydroKeyVisible ? "text" : "password"} autoComplete="new-password" maxLength={512} value={payHydroApiKey} onChange={(event) => { setPayHydroApiKey(event.target.value); setPayHydroKeyCopied(false); }} placeholder={t("settings.billingPayHydroKeyMissingPlaceholder")} disabled={loading || busy || !payHydroSettingsAvailable} /><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => void copyPayHydroApiKey()} disabled={!payHydroApiKey || loading || busy} title={payHydroKeyCopied ? t("settings.billingPayHydroKeyCopied") : t("settings.billingPayHydroCopyKey")} aria-label={payHydroKeyCopied ? t("settings.billingPayHydroKeyCopied") : t("settings.billingPayHydroCopyKey")}>{payHydroKeyCopied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}</button><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => setPayHydroKeyVisible((visible) => !visible)} disabled={loading || busy || !payHydroApiKey} title={t(payHydroKeyVisible ? "settings.billingPayHydroHideKey" : "settings.billingPayHydroShowKey")} aria-label={t(payHydroKeyVisible ? "settings.billingPayHydroHideKey" : "settings.billingPayHydroShowKey")}>{payHydroKeyVisible ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}</button>{payHydroKeyConfigured && <button type="button" className="api-key-clear" onMouseDown={(event) => event.preventDefault()} onClick={() => void savePayHydroSettings(true)} disabled={loading || busy || !payHydroSettingsAvailable} title={t("settings.billingPayHydroClearKey")} aria-label={t("settings.billingPayHydroClearKey")}><Trash2 size={16} aria-hidden="true" /></button>}</div></label>
        <div className="web-billing-payhydro-actions">
          <span className={payHydroKeyConfigured ? "web-billing-payhydro-status is-configured" : "web-billing-payhydro-status"}>{payHydroKeyConfigured ? t("settings.billingPayHydroKeyConfigured") : t("settings.billingPayHydroKeyNotConfigured")}</span>
          <button className="primary" type="button" onClick={() => void savePayHydroSettings()} disabled={loading || busy || !payHydroSettingsAvailable}>{busy ? t("settings.billingProcessing") : t("settings.billingPayHydroSave")}</button>
        </div>
        {!payHydroSettingsAvailable && <p className="web-auth-hint">{t("settings.billingPayHydroStorageUnavailable")}</p>}
      </div>
    </section>}
    {!admin && billing && <>
      <BillingSummary billing={billing} t={t} />
      <BillingTopUp billing={billing} amountFen={topUpAmountFen} onAmountChange={setTopUpAmountFen} onCreate={() => void createTopUp()} busy={busy} order={topUpOrder} t={t} />
    </>}
    {admin && <section className="web-billing-section">
      <h2>{t("settings.billingAccountsSection")}</h2>
      <label className="web-billing-account-picker">{t("settings.billingSelectAccount")}<select aria-label={t("settings.billingAccountAccessible")} value={accountId} disabled={!accounts.length || busy} onChange={(event) => setAccountId(event.target.value)}><option value="">{t("settings.billingSelectAccountPlaceholder")}</option>{accounts.map((item) => <option key={item.id} value={item.id}>{item.display_name}（{item.login} · {item.email}）</option>)}</select></label>
      {loading ? <p className="web-auth-hint">{t("settings.billingAccountLoading")}</p> : billing && grant ? <>
        <div className="web-auth-summary"><div><span>{t("settings.billingBalance")}</span><strong>{amount(billing.balance_units)}</strong></div>{(billing.debt_units ?? 0) > 0 && <div><span>{t("settings.billingUnpaid")}</span><strong>{amount(billing.debt_units ?? 0)}</strong></div>}<div><span>{t("settings.billingMonthUsedQuota")}</span><strong>{amount(billing.monthly_subscription?.used_units ?? 0)} / {amount((billing.monthly_subscription?.quota_fen ?? 0) * 1_000_000)}</strong></div><div><span>{t("settings.billingSubscriptionRemaining")}</span><strong>{amount(billing.monthly_subscription?.remaining_units ?? 0)}</strong></div></div>
        <div className="web-billing-plan-form">
          <label>{t("settings.billingSubscriptionAmountLabel")}<input aria-label={t("settings.billingSubscriptionAmountAccessible")} type="number" min="0" step="0.01" value={quota} onChange={(event) => setQuota(event.target.value)} disabled={busy} /></label>
          <p className="web-auth-hint">{t("settings.billingSubscriptionDescription")}</p>
          <button className="web-auth-submit" type="button" onClick={() => void saveSubscription()} disabled={busy}>{t("settings.billingSaveSubscription")}</button>
        </div>
        <form className="web-billing-balance-form" onSubmit={(event) => void adjustBalance(event)}>
          <label>{t("settings.billingAdjustmentAmountLabel")}<input aria-label={t("settings.billingAdjustmentAmountAccessible")} type="number" step="0.01" value={adjustment} onChange={(event) => setAdjustment(event.target.value)} placeholder={t("settings.billingAdjustmentAmountPlaceholder")} disabled={busy} /></label>
          <label>{t("settings.billingAdjustmentNoteLabel")}<input aria-label={t("settings.billingAdjustmentNoteAccessible")} value={note} onChange={(event) => setNote(event.target.value)} maxLength={200} placeholder={t("settings.billingAdjustmentNotePlaceholder")} disabled={busy} /></label>
          <button className="web-auth-submit" type="submit" disabled={busy}>{busy ? t("settings.billingProcessing") : t("settings.billingAdjustBalance")}</button>
        </form>
        <BillingHistory transactions={billing.transactions.slice(0, 10)} t={t} />
      </> : !accountId ? <p className="web-auth-hint">{t("settings.billingNoAccounts")}</p> : null}
    </section>}
    {feedback && <p className={feedback.kind === "error" ? "web-auth-error" : "web-auth-message"} role={feedback.kind === "error" ? "alert" : "status"}>{feedback.text}</p>}
    {!admin && loading && <p className="web-auth-hint">{t("settings.billingLoading")}</p>}
    {!admin && !loading && !billing && <p className="web-auth-error" role="alert">{feedback?.text ?? t("settings.billingReadFailed")}</p>}
  </section>;
}
