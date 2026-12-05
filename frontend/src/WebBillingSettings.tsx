import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, ChevronDown, ChevronUp, Copy, Eye, EyeOff, Trash2 } from "lucide-react";
import { api, type RuntimeEventConnectionStatus, type WebAccount, type WebBillingAccount, type WebBillingPaymentOrder, type WebBillingTransaction, type WebSubscriptionPlan } from "./api";
import { useI18n } from "./i18n";
import { subscribeRuntimeEvents, subscribeRuntimeEventStatus } from "./runtime-events";
import { ModalShell } from "./Modal";
import "./DeleteDialog.css";

function amount(units: number): string {
  return `¥${(units / 100_000_000).toFixed(2)}`;
}

function transactionCost(item: WebBillingTransaction): number {
  return item.native_amount_units ?? Math.max(-item.amount_units, 0)
    + (item.subscription_amount_units ?? 0) + (item.unpaid_amount_units ?? 0);
}

function transactionDetails(item: WebBillingTransaction, t: ReturnType<typeof useI18n>["t"], formatNumber: ReturnType<typeof useI18n>["formatNumber"]): string {
  if (item.kind === "adjustment") return item.note;
  const subscription = item.subscription_amount_units ?? 0;
  const balanceCharge = Math.max(-item.amount_units, 0);
  const unpaid = item.unpaid_amount_units ?? 0;
  if (item.service_category && item.meter_quantity !== null && item.meter_quantity !== undefined) {
    const categoryKey = `settings.billingService.${item.service_category}` as Parameters<typeof t>[0];
    const unitKey = `settings.billingUnit.${item.meter_unit || "unit"}` as Parameters<typeof t>[0];
    const totalCost = transactionCost(item);
    return t("settings.billingServiceTransactionDetail", {
      note: item.note, category: t(categoryKey),
      quantity: formatNumber(item.meter_quantity), unit: t(unitKey),
      price: amount(totalCost),
      subscription: amount(subscription), balance: amount(balanceCharge),
      unpaid: unpaid ? t("settings.billingUnpaidSuffix", { amount: amount(unpaid) }) : "",
    });
  }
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

function BillingSummary({ billing, t, showPrices = true, balanceControls }: { billing: WebBillingAccount; t: ReturnType<typeof useI18n>["t"]; showPrices?: boolean; balanceControls?: ReactNode }) {
  const nativePrices: [string, number | undefined][] = [
    [t("settings.billingSearchPriceLabel"), billing.web_search_price_fen_per_1000_calls],
    [t("settings.billingFetchPriceLabel"), billing.web_fetch_price_fen_per_1000_calls],
    [t("settings.billingResearchPriceLabel"), billing.web_research_price_fen_per_call],
    [t("settings.billingAudioPriceLabel"), billing.audio_price_fen_per_minute],
    [t("settings.billingVideoPriceLabel"), billing.video_price_fen_per_100_frames],
    [t("settings.billingOcrPriceLabel"), billing.ocr_price_fen_per_page],
    [t("settings.billingImageGenerationPriceLabel"), billing.image_generation_price_fen_per_image],
    [t("settings.billingVideoGenerationPriceLabel"), billing.video_generation_price_fen_per_second],
    [t("settings.billingPodcastGenerationPriceLabel"), billing.podcast_generation_price_fen_per_minute],
  ];
  return <div className="web-billing-summary-groups">
    {showPrices && <section className="web-billing-summary-group" aria-label={t("settings.billingPriceGroup")}>
      <h2>{t("settings.billingPriceGroup")}</h2>
      <div className="web-auth-summary web-billing-summary-pair">
        <div><span>{t("settings.billingInputPrice")}</span><strong>{billing.input_price_fen_per_million ? `¥${(billing.input_price_fen_per_million / 100).toFixed(2)}` : t("settings.billingNotEnabled")}</strong></div>
        <div><span>{t("settings.billingOutputPrice")}</span><strong>{billing.output_price_fen_per_million ? `¥${(billing.output_price_fen_per_million / 100).toFixed(2)}` : t("settings.billingNotEnabled")}</strong></div>
      </div>
      <h3>{t("settings.billingNativePriceSection")}</h3>
      <div className="web-auth-summary web-billing-native-summary">
        {nativePrices.map(([label, price]) => <div key={label}><span>{label}</span><strong>{price ? `¥${(price / 100).toFixed(2)}` : t("settings.billingNotEnabled")}</strong></div>)}
      </div>
      <p className="web-auth-hint">{t("settings.billingUserPriceReadonlyNote")}</p>
      {(!billing.input_price_fen_per_million || !billing.output_price_fen_per_million) && <p className="web-auth-hint">{t("settings.billingPricesMissing")}</p>}
    </section>}
    <section className="web-billing-summary-group" aria-label={t("settings.billingBalanceGroup")}>
      <h2>{t("settings.billingBalanceGroup")}</h2>
      <div className="web-auth-summary web-billing-summary-pair">
        <div><span>{t("settings.billingBalance")}</span><strong>{amount(billing.balance_units)}</strong></div>
        {(billing.debt_units ?? 0) > 0 && <div><span>{t("settings.billingUnpaid")}</span><strong>{amount(billing.debt_units ?? 0)}</strong></div>}
      </div>
      {balanceControls}
    </section>
    <section className="web-billing-summary-group" aria-label={t("settings.billingSubscriptionGroup")}>
      <h2>{t("settings.billingSubscriptionGroup")}</h2>
      <div className="web-auth-summary">
        <div><span>{t("settings.billingMonthUsedQuota")}</span><strong>{amount(billing.monthly_subscription?.used_units ?? 0)} / {amount((billing.monthly_subscription?.quota_fen ?? 0) * 1_000_000)}</strong></div>
        <div><span>{t("settings.billingSubscriptionRemaining")}</span><strong>{amount(billing.monthly_subscription?.remaining_units ?? 0)}</strong></div>
        {billing.monthly_subscription?.period_kind !== "none" && billing.monthly_subscription?.period_kind && <div><span>{t(billing.monthly_subscription.period_kind === "day" ? "settings.billingDailyLimit" : "settings.billingWeeklyLimit")}</span><strong>{amount(billing.monthly_subscription.period_used_units ?? 0)} / {amount((billing.monthly_subscription.period_quota_fen ?? 0) * 1_000_000)}</strong></div>}
      </div>
      <BillingSubscriptions billing={billing} t={t} />
    </section>
  </div>;
}

function BillingSubscriptions({ billing, t }: { billing: WebBillingAccount; t: ReturnType<typeof useI18n>["t"] }) {
  const { formatDateTime } = useI18n();
  const dateOptions = { dateStyle: "medium", timeStyle: "medium" } as const;
  return <>
    {billing.current_subscription && <p className="web-auth-message">{t("settings.billingCurrentPlan", {
      name: billing.current_subscription.plan_name,
      starts: formatDateTime(billing.current_subscription.starts_at, dateOptions),
      expires: formatDateTime(billing.current_subscription.expires_at, dateOptions),
    })}</p>}
    {!!billing.upcoming_subscriptions?.length && <section aria-label={t("settings.billingUpcomingPlans")}>
      <h3>{t("settings.billingUpcomingPlans")}</h3>
      <p className="web-auth-hint">{t("settings.billingUpcomingPlansHint")}</p>
      <div className="web-auth-billing-list">{billing.upcoming_subscriptions.map((subscription) => <div className="web-auth-billing-row" key={subscription.id}>
        <div><strong>{subscription.plan_name}</strong>
          <span>{t("settings.billingSubscriptionDates", { starts: formatDateTime(subscription.starts_at, dateOptions), expires: formatDateTime(subscription.expires_at, dateOptions) })}</span>
          <span>{t("settings.billingUpcomingQuota", { amount: amount(subscription.monthly_quota_fen * 1_000_000) })}{subscription.period_kind !== "none" && ` · ${t(subscription.period_kind === "day" ? "settings.billingDailyLimit" : "settings.billingWeeklyLimit")}: ${amount(subscription.period_quota_fen * 1_000_000)}`}</span>
        </div>
        <div><strong>{amount(subscription.price_fen * 1_000_000)}</strong></div>
      </div>)}</div>
    </section>}
  </>;
}

function BillingHistory({ billing, admin = false, t }: { billing: WebBillingAccount; admin?: boolean; t: ReturnType<typeof useI18n>["t"] }) {
  const [expanded, setExpanded] = useState(false);
  const [pagedBilling, setPagedBilling] = useState<WebBillingAccount | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const requestVersion = useRef(0);
  useEffect(() => {
    ++requestVersion.current;
    setPagedBilling(null);
    setLoading(false);
    setError("");
    return () => { ++requestVersion.current; };
  }, [billing]);
  const shown = pagedBilling ?? billing;
  const total = shown.transactions_pagination?.total ?? shown.transactions.length;
  const pagination = shown.transactions_pagination?.page_size === 10 ? shown.transactions_pagination : { page: 1, page_size: 10, total, pages: Math.max(1, Math.ceil(total / 10)) };
  async function changePage(page: number) {
    const version = ++requestVersion.current;
    setLoading(true);
    setError("");
    try {
      const value = admin ? await api.webAuth.adminAccountBilling(billing.account_id, page) : await api.webAuth.billing(page);
      if (requestVersion.current === version) setPagedBilling(value);
    } catch (cause) {
      if (requestVersion.current === version) setError(cause instanceof Error ? cause.message : t("settings.billingReadFailed"));
    } finally {
      if (requestVersion.current === version) setLoading(false);
    }
  }
  return <section className="web-billing-history">
    <button className="web-billing-history-toggle" type="button" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>
      <span>{t("settings.billingHistory", { count: pagination.total })}</span>{expanded ? <ChevronUp size={16} aria-hidden="true" /> : <ChevronDown size={16} aria-hidden="true" />}
    </button>
    {expanded && <>
      {shown.transactions.length
        ? <div className="web-auth-billing-list" aria-busy={loading}>{shown.transactions.slice(0, 10).map((item) => <BillingRow key={item.id} item={item} t={t} />)}</div>
        : <p className="web-auth-hint">{t("settings.billingHistoryEmpty")}</p>}
      {pagination.pages > 1 && <nav className="web-billing-history-pagination" aria-label={t("settings.billingHistoryPagination")}>
        <button type="button" className="web-auth-secondary" disabled={loading || pagination.page <= 1} onClick={() => void changePage(pagination.page - 1)}>{t("settings.billingHistoryPrevious")}</button>
        <span className="web-auth-hint" aria-live="polite">{t("settings.billingHistoryPage", { page: pagination.page, pages: pagination.pages, total: pagination.total })}</span>
        <button type="button" className="web-auth-secondary" disabled={loading || pagination.page >= pagination.pages} onClick={() => void changePage(pagination.page + 1)}>{t("settings.billingHistoryNext")}</button>
      </nav>}
      {error && <p className="web-auth-error" role="alert">{error}</p>}
    </>}
  </section>;
}

function BillingRow({ item, t }: { item: WebBillingTransaction; t: ReturnType<typeof useI18n>["t"] }) {
  const { formatDateTime, formatNumber } = useI18n();
  const displayAmount = item.kind === "usage" ? -transactionCost(item) : item.amount_units;
  return <div className="web-auth-billing-row"><div><strong>{item.kind === "usage" ? t("settings.billingModelUsage") : item.payment_order_id ? t("settings.billingTopUpTitle") : t("settings.billingBalanceAdjustment")}</strong><span>{transactionDetails(item, t, formatNumber)}</span></div><div><strong className={displayAmount < 0 ? "web-auth-billing-debit" : "web-auth-billing-credit"}>{displayAmount < 0 ? `-${amount(-displayAmount)}` : amount(displayAmount)}</strong><span>{formatDateTime(item.created_at)}</span></div></div>;
}

function BillingTopUp({ billing, amountYuan, onAmountChange, onCreate, selectedPlanId, onPlanChange, onSubscribe, busy, order, t }: {
  billing: WebBillingAccount;
  amountYuan: string;
  onAmountChange: (value: string) => void;
  onCreate: () => void;
  selectedPlanId: string;
  onPlanChange: (value: string) => void;
  onSubscribe: () => void;
  busy: boolean;
  order: WebBillingPaymentOrder | null;
  t: ReturnType<typeof useI18n>["t"];
}) {
  return <section className="web-billing-topup">
    <h2>{t("settings.billingTopUpTitle")}</h2>
    {billing.topup_enabled ? <div className="web-billing-topup-controls">
      <label>{t("settings.billingTopUpAmount")}<input type="number" min="1" max="100000000" step="0.01" value={amountYuan} disabled={busy} onChange={(event) => onAmountChange(event.target.value)} /></label>
      <button className="web-auth-submit" type="button" onClick={onCreate} disabled={busy}>{busy ? t("settings.billingProcessing") : t("settings.billingCreateQr")}</button>
      {billing.subscription_plans?.length ? <>
        <label>{t("settings.billingChoosePlan")}<select value={selectedPlanId} disabled={busy} onChange={(event) => onPlanChange(event.target.value)}>
          {billing.subscription_plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.name} · {amount(plan.price_fen * 1_000_000)} / {t("settings.billingPerMonth")}</option>)}
        </select></label>
        <button className="web-auth-submit" type="button" onClick={onSubscribe} disabled={busy || !selectedPlanId}>{busy ? t("settings.billingProcessing") : t("settings.billingSubscribe")}</button>
      </> : null}
    </div> : <p className="web-auth-hint">{t("settings.billingTopUpUnavailable")}</p>}
    {order && <div className="web-billing-topup-order" aria-live="polite">
      {order.qr_data && order.status === "pending" && <img src={order.qr_data.startsWith("data:") ? order.qr_data : `data:image/png;base64,${order.qr_data}`} alt={t("settings.billingQrAlt")} />}
      <div><strong>{t(`settings.billingOrderStatus.${order.status}`)}</strong><span>{amount(order.amount_fen * 1_000_000)}</span></div>
      {order.status === "pending" && <p className="web-auth-hint">{t(order.product_kind === "subscription" ? "settings.billingWaitingSubscription" : "settings.billingWaitingPayment")}</p>}
    </div>}
  </section>;
}

export function WebBillingSettings({ admin = false }: { admin?: boolean }) {
  const { t } = useI18n();
  const [inputPrice, setInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [nativePrices, setNativePrices] = useState({ web_search: "", web_fetch: "", web_research: "", audio: "", video: "", ocr: "", image_generation: "", video_generation: "", podcast_generation: "" });
  const [payHydroApiKey, setPayHydroApiKey] = useState("");
  const [payHydroKeyConfigured, setPayHydroKeyConfigured] = useState(false);
  const [payHydroKeyVisible, setPayHydroKeyVisible] = useState(false);
  const [payHydroKeyCopied, setPayHydroKeyCopied] = useState(false);
  const [payHydroBaseUrl, setPayHydroBaseUrl] = useState("");
  const [payHydroSettingsAvailable, setPayHydroSettingsAvailable] = useState(true);
  const [accounts, setAccounts] = useState<WebAccount[]>([]);
  const [accountId, setAccountId] = useState("");
  const [billing, setBilling] = useState<WebBillingAccount | null>(null);
  const [topUpAmount, setTopUpAmount] = useState("5.00");
  const [topUpOrder, setTopUpOrder] = useState<WebBillingPaymentOrder | null>(null);
  const [selectedPlanId, setSelectedPlanId] = useState("");
  const [selectedAssignmentPlanId, setSelectedAssignmentPlanId] = useState("");
  const [pendingAssignment, setPendingAssignment] = useState<{ accountId: string; planId: string; planName: string; currentPlanName: string } | null>(null);
  const [pendingCancellation, setPendingCancellation] = useState(false);
  const [subscriptionPlans, setSubscriptionPlans] = useState<WebSubscriptionPlan[]>([]);
  const [editingPlanId, setEditingPlanId] = useState("");
  const [planName, setPlanName] = useState("");
  const [planPrice, setPlanPrice] = useState("");
  const [planQuota, setPlanQuota] = useState("");
  const [planPeriodKind, setPlanPeriodKind] = useState<"none" | "day" | "week">("none");
  const [planPeriodQuota, setPlanPeriodQuota] = useState("");
  const [planActive, setPlanActive] = useState(true);
  const [eventStreamStatus, setEventStreamStatus] = useState<RuntimeEventConnectionStatus>("disconnected");
  const [lastBillingSync, setLastBillingSync] = useState<Date | null>(null);
  const [adjustment, setAdjustment] = useState("");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const accountLoadVersion = useRef(0);

  useEffect(() => {
    setSelectedAssignmentPlanId((current) => subscriptionPlans.some((plan) => plan.id === current && plan.active)
      ? current : subscriptionPlans.find((plan) => plan.active)?.id ?? "");
  }, [subscriptionPlans]);

  async function loadAccount(id: string) {
    const requestVersion = ++accountLoadVersion.current;
    if (!id) { setBilling(null); setLoading(false); return; }
    setLoading(true);
    setBilling(null);
    setFeedback(null);
    try {
      const accountBilling = await api.webAuth.adminAccountBilling(id);
      if (requestVersion !== accountLoadVersion.current) return;
      setBilling(accountBilling);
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
          setNativePrices({
            web_search: ((price.web_search_price_fen_per_1000_calls ?? 0) / 100).toFixed(2),
            web_fetch: ((price.web_fetch_price_fen_per_1000_calls ?? 0) / 100).toFixed(2),
            web_research: ((price.web_research_price_fen_per_call ?? 0) / 100).toFixed(2),
            audio: ((price.audio_price_fen_per_minute ?? 0) / 100).toFixed(2),
            video: ((price.video_price_fen_per_100_frames ?? 0) / 100).toFixed(2),
            ocr: ((price.ocr_price_fen_per_page ?? 0) / 100).toFixed(2),
            image_generation: ((price.image_generation_price_fen_per_image ?? 0) / 100).toFixed(2),
            video_generation: ((price.video_generation_price_fen_per_second ?? 0) / 100).toFixed(2),
            podcast_generation: ((price.podcast_generation_price_fen_per_minute ?? 0) / 100).toFixed(2),
          });
        }
      }));
      tasks.push(api.webAuth.adminSubscriptionPlans().then(({ items }) => {
        if (active) {
          setSubscriptionPlans(items);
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
          const plans = value.subscription_plans ?? [];
          if (plans.length) setSelectedPlanId((current) => plans.some((plan) => plan.id === current) ? current : plans[0].id);
          setLastBillingSync(new Date());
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
    if (!topUpOrder || topUpOrder.status !== "pending") return;
    let active = true;
    let timer: number | undefined;
    const delay = eventStreamStatus === "connected" ? 15000 : 5000;
    const poll = async () => {
      try {
        const result = await api.webAuth.billingTopUpOrder(topUpOrder.id);
        if (!active) return;
        setTopUpOrder(result.order);
        if (result.order.status === "paid") {
          setBilling(await api.webAuth.billing());
          setFeedback({ kind: "success", text: t("settings.billingTopUpPaid") });
          return;
        }
      } catch (error) {
        if (active) setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingTopUpQueryFailed") });
      }
      if (active) timer = window.setTimeout(() => { void poll(); }, delay);
    };
    timer = window.setTimeout(() => { void poll(); }, delay);
    return () => { active = false; if (timer !== undefined) window.clearTimeout(timer); };
  }, [eventStreamStatus, topUpOrder?.id, topUpOrder?.status, t]);

  async function createTopUp() {
    const yuan = Number(topUpAmount);
    const amountFen = Math.round(yuan * 100);
    if (!Number.isFinite(yuan) || yuan < 1 || yuan > 100_000_000 || Math.abs(yuan * 100 - amountFen) > 0.000001) {
      setFeedback({ kind: "error", text: t("settings.billingTopUpAmountInvalid") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.createBillingTopUp(amountFen);
      setTopUpOrder(result.order);
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingTopUpCreateFailed") });
    } finally { setBusy(false); }
  }

  async function createSubscription() {
    if (!selectedPlanId) return;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.createBillingSubscription(selectedPlanId);
      setTopUpOrder(result.order);
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingSubscribeFailed") });
    } finally { setBusy(false); }
  }

  async function assignSubscription() {
    if (!pendingAssignment || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      setBilling(await api.webAuth.adminAssignSubscription(pendingAssignment.accountId, pendingAssignment.planId));
      setFeedback({ kind: "success", text: t("settings.billingAssignPlanSaved", { name: pendingAssignment.planName }) });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingAssignPlanFailed") });
    } finally { setBusy(false); setPendingAssignment(null); }
  }

  async function cancelSubscription() {
    if (!billing || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.adminCancelSubscription(billing.account_id);
      setBilling(result.billing);
      setFeedback({ kind: "success", text: t("settings.billingCancelSubscriptionSaved", { count: result.cancelled_subscriptions }) });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingCancelSubscriptionFailed") });
    } finally { setBusy(false); setPendingCancellation(false); }
  }

  function editPlan(plan: WebSubscriptionPlan) {
    setEditingPlanId(plan.id);
    setPlanName(plan.name);
    setPlanPrice((plan.price_fen / 100).toFixed(2));
    setPlanQuota((plan.monthly_quota_fen / 100).toFixed(2));
    setPlanPeriodKind(plan.period_kind);
    setPlanPeriodQuota(plan.period_quota_fen ? (plan.period_quota_fen / 100).toFixed(2) : "");
    setPlanActive(plan.active);
  }

  function resetPlanForm() {
    setEditingPlanId("");
    setPlanName("");
    setPlanPrice("");
    setPlanQuota("");
    setPlanPeriodKind("none");
    setPlanPeriodQuota("");
    setPlanActive(true);
  }

  async function savePlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const priceFen = Math.round(Number(planPrice) * 100);
    const quotaFen = Math.round(Number(planQuota) * 100);
    const periodFen = Math.round(Number(planPeriodQuota || 0) * 100);
    if (!planName.trim() || !Number.isFinite(priceFen) || priceFen < 1 || !Number.isFinite(quotaFen) || quotaFen < 1 ||
        (planPeriodKind !== "none" && (!Number.isFinite(periodFen) || periodFen < 1 || periodFen > quotaFen)) ||
        Math.abs(Number(planPrice) * 100 - priceFen) > 0.000001 || Math.abs(Number(planQuota) * 100 - quotaFen) > 0.000001 ||
        (planPeriodKind !== "none" && Math.abs(Number(planPeriodQuota) * 100 - periodFen) > 0.000001)) {
      setFeedback({ kind: "error", text: t("settings.billingPlanValidation") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const payload = { name: planName.trim(), price_fen: priceFen, monthly_quota_fen: quotaFen, period_kind: planPeriodKind, period_quota_fen: planPeriodKind === "none" ? 0 : periodFen, active: planActive };
      const result = editingPlanId
        ? await api.webAuth.updateAdminSubscriptionPlan(editingPlanId, payload)
        : await api.webAuth.createAdminSubscriptionPlan(payload);
      setSubscriptionPlans((current) => {
        const next = current.filter((plan) => plan.id !== result.plan.id);
        next.push(result.plan);
        return next.sort((a, b) => a.price_fen - b.price_fen || a.name.localeCompare(b.name));
      });
      resetPlanForm();
      setFeedback({ kind: "success", text: t("settings.billingPlanSaved") });
    } catch (error) {
      setFeedback({ kind: "error", text: error instanceof Error ? error.message : t("settings.billingPlanSaveFailed") });
    } finally { setBusy(false); }
  }

  async function savePrices() {
    const input = Number(inputPrice);
    const output = Number(outputPrice);
    const nativeValues = Object.values(nativePrices).map((value) => value.trim() ? Number(value) : 0);
    if (!Number.isFinite(input) || input <= 0 || !Number.isFinite(output) || output <= 0 ||
        Math.abs(input * 100 - Math.round(input * 100)) > 0.000001 || Math.abs(output * 100 - Math.round(output * 100)) > 0.000001 ||
        nativeValues.some((value) => !Number.isFinite(value) || value < 0 || Math.abs(value * 100 - Math.round(value * 100)) > 0.000001)) {
      setFeedback({ kind: "error", text: t("settings.billingPriceValidation") });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const result = await api.webAuth.saveAdminBillingPrice(Math.round(input * 100), Math.round(output * 100), {
        web_search_price_fen_per_1000_calls: Math.round(nativeValues[0] * 100),
        web_fetch_price_fen_per_1000_calls: Math.round(nativeValues[1] * 100),
        web_research_price_fen_per_call: Math.round(nativeValues[2] * 100),
        audio_price_fen_per_minute: Math.round(nativeValues[3] * 100),
        video_price_fen_per_100_frames: Math.round(nativeValues[4] * 100),
        ocr_price_fen_per_page: Math.round(nativeValues[5] * 100),
        image_generation_price_fen_per_image: Math.round(nativeValues[6] * 100),
        video_generation_price_fen_per_second: Math.round(nativeValues[7] * 100),
        podcast_generation_price_fen_per_minute: Math.round(nativeValues[8] * 100),
      });
      setInputPrice((result.input_price_fen_per_million / 100).toFixed(2));
      setOutputPrice((result.output_price_fen_per_million / 100).toFixed(2));
      setNativePrices({
        web_search: ((result.web_search_price_fen_per_1000_calls ?? 0) / 100).toFixed(2),
        web_fetch: ((result.web_fetch_price_fen_per_1000_calls ?? 0) / 100).toFixed(2),
        web_research: ((result.web_research_price_fen_per_call ?? 0) / 100).toFixed(2),
        audio: ((result.audio_price_fen_per_minute ?? 0) / 100).toFixed(2),
        video: ((result.video_price_fen_per_100_frames ?? 0) / 100).toFixed(2),
        ocr: ((result.ocr_price_fen_per_page ?? 0) / 100).toFixed(2),
        image_generation: ((result.image_generation_price_fen_per_image ?? 0) / 100).toFixed(2),
        video_generation: ((result.video_generation_price_fen_per_second ?? 0) / 100).toFixed(2),
        podcast_generation: ((result.podcast_generation_price_fen_per_minute ?? 0) / 100).toFixed(2),
      });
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

  async function adjustBalance(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const yuan = Number(adjustment);
    if (!billing || billing.account_id !== accountId || !Number.isFinite(yuan) || yuan === 0 || Math.abs(yuan * 100 - Math.round(yuan * 100)) > 0.000001) {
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
      </div>
      <h3>{t("settings.billingNativePriceSection")}</h3>
      <div className="context-settings-form web-billing-native-price-form">
        <label>{t("settings.billingSearchPriceLabel")}<input aria-label={t("settings.billingSearchPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.web_search} onChange={(event) => setNativePrices((prices) => ({ ...prices, web_search: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingFetchPriceLabel")}<input aria-label={t("settings.billingFetchPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.web_fetch} onChange={(event) => setNativePrices((prices) => ({ ...prices, web_fetch: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingResearchPriceLabel")}<input aria-label={t("settings.billingResearchPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.web_research} onChange={(event) => setNativePrices((prices) => ({ ...prices, web_research: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingAudioPriceLabel")}<input aria-label={t("settings.billingAudioPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.audio} onChange={(event) => setNativePrices((prices) => ({ ...prices, audio: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingVideoPriceLabel")}<input aria-label={t("settings.billingVideoPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.video} onChange={(event) => setNativePrices((prices) => ({ ...prices, video: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingOcrPriceLabel")}<input aria-label={t("settings.billingOcrPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.ocr} onChange={(event) => setNativePrices((prices) => ({ ...prices, ocr: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingImageGenerationPriceLabel")}<input aria-label={t("settings.billingImageGenerationPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.image_generation} onChange={(event) => setNativePrices((prices) => ({ ...prices, image_generation: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingVideoGenerationPriceLabel")}<input aria-label={t("settings.billingVideoGenerationPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.video_generation} onChange={(event) => setNativePrices((prices) => ({ ...prices, video_generation: event.target.value }))} disabled={loading || busy} /></label>
        <label>{t("settings.billingPodcastGenerationPriceLabel")}<input aria-label={t("settings.billingPodcastGenerationPriceLabel")} type="number" min="0" step="0.01" value={nativePrices.podcast_generation} onChange={(event) => setNativePrices((prices) => ({ ...prices, podcast_generation: event.target.value }))} disabled={loading || busy} /></label>
        <button className="primary" type="button" onClick={() => void savePrices()} disabled={loading || busy}>{t("settings.billingSavePrice")}</button>
      </div>
    </section>}
    {admin && <section className="web-billing-section">
      <h2>{t("settings.billingPlansSection")}</h2>
      <p className="web-auth-hint">{t("settings.billingPlansDescription")}</p>
      <form className="web-billing-plan-catalog-form" onSubmit={(event) => void savePlan(event)}>
        <label>{t("settings.billingPlanName")}<input value={planName} maxLength={80} onChange={(event) => setPlanName(event.target.value)} disabled={busy} /></label>
        <label>{t("settings.billingPlanPrice")}<input type="number" min="0.01" step="0.01" value={planPrice} onChange={(event) => setPlanPrice(event.target.value)} disabled={busy} /></label>
        <label>{t("settings.billingPlanMonthlyQuota")}<input type="number" min="0.01" step="0.01" value={planQuota} onChange={(event) => setPlanQuota(event.target.value)} disabled={busy} /></label>
        <label>{t("settings.billingPeriodKind")}<select value={planPeriodKind} onChange={(event) => setPlanPeriodKind(event.target.value as "none" | "day" | "week")} disabled={busy}><option value="none">{t("settings.billingNoPeriodLimit")}</option><option value="day">{t("settings.billingDailyLimit")}</option><option value="week">{t("settings.billingWeeklyLimit")}</option></select></label>
        {planPeriodKind !== "none" && <label>{t("settings.billingPeriodQuota")}<input type="number" min="0.01" step="0.01" value={planPeriodQuota} onChange={(event) => setPlanPeriodQuota(event.target.value)} disabled={busy} /></label>}
        <label className="web-billing-plan-active"><input type="checkbox" checked={planActive} onChange={(event) => setPlanActive(event.target.checked)} disabled={busy} />{t("settings.billingPlanAvailable")}</label>
        <div className="web-billing-plan-actions"><button className="primary" type="submit" disabled={busy}>{editingPlanId ? t("settings.billingPlanUpdate") : t("settings.billingPlanCreate")}</button>{editingPlanId && <button type="button" onClick={resetPlanForm} disabled={busy}>{t("common.cancel")}</button>}</div>
      </form>
      <div className="web-billing-plan-list">{subscriptionPlans.map((plan) => <div className="web-billing-plan-row" key={plan.id}>
        <div><strong>{plan.name}</strong><span>{amount(plan.price_fen * 1_000_000)} / {t("settings.billingPerMonth")} · {t("settings.billingPlanIncludes", { amount: amount(plan.monthly_quota_fen * 1_000_000) })}{plan.period_kind !== "none" ? ` · ${t(plan.period_kind === "day" ? "settings.billingDailyLimit" : "settings.billingWeeklyLimit")} ${amount(plan.period_quota_fen * 1_000_000)}` : ""}</span></div>
        <div><span>{plan.active ? t("settings.billingPlanAvailable") : t("settings.billingPlanUnavailable")}</span><button type="button" onClick={() => editPlan(plan)} disabled={busy}>{t("settings.billingPlanEdit")}</button></div>
      </div>)}{!subscriptionPlans.length && <p className="web-auth-hint">{t("settings.billingPlansEmpty")}</p>}</div>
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
      <BillingTopUp billing={billing} amountYuan={topUpAmount} onAmountChange={setTopUpAmount} onCreate={() => void createTopUp()} selectedPlanId={selectedPlanId} onPlanChange={setSelectedPlanId} onSubscribe={() => void createSubscription()} busy={busy} order={topUpOrder} t={t} />
      <BillingHistory billing={billing} t={t} />
    </>}
    {admin && <section className="web-billing-section">
      <h2>{t("settings.billingAccountsSection")}</h2>
      <label className="web-billing-account-picker">{t("settings.billingSelectAccount")}<select aria-label={t("settings.billingAccountAccessible")} value={accountId} disabled={!accounts.length || busy} onChange={(event) => setAccountId(event.target.value)}><option value="">{t("settings.billingSelectAccountPlaceholder")}</option>{accounts.map((item) => <option key={item.id} value={item.id}>{item.display_name}（{item.login} · {item.email}）</option>)}</select></label>
      {loading ? <p className="web-auth-hint">{t("settings.billingAccountLoading")}</p> : billing ? <>
        <BillingSummary billing={billing} t={t} showPrices={false} balanceControls={<form className="web-billing-balance-form" onSubmit={(event) => void adjustBalance(event)}>
          <label>{t("settings.billingAdjustmentAmountLabel")}<input aria-label={t("settings.billingAdjustmentAmountAccessible")} type="number" step="0.01" value={adjustment} onChange={(event) => setAdjustment(event.target.value)} placeholder={t("settings.billingAdjustmentAmountPlaceholder")} disabled={busy} /></label>
          <label>{t("settings.billingAdjustmentNoteLabel")}<input aria-label={t("settings.billingAdjustmentNoteAccessible")} value={note} onChange={(event) => setNote(event.target.value)} maxLength={200} placeholder={t("settings.billingAdjustmentNotePlaceholder")} disabled={busy} /></label>
          <button className="web-auth-submit" type="submit" disabled={busy}>{busy ? t("settings.billingProcessing") : t("settings.billingAdjustBalance")}</button>
        </form>} />
        <div className="web-billing-plan-form">
          <label>{t("settings.billingAssignPlanLabel")}<select aria-label={t("settings.billingAssignPlanAccessible")} value={selectedAssignmentPlanId} onChange={(event) => setSelectedAssignmentPlanId(event.target.value)} disabled={busy || !subscriptionPlans.some((plan) => plan.active)}>
            {subscriptionPlans.filter((plan) => plan.active).map((plan) => <option key={plan.id} value={plan.id}>{plan.name} · {amount(plan.price_fen * 1_000_000)} / {t("settings.billingPerMonth")} · {t("settings.billingPlanIncludes", { amount: amount(plan.monthly_quota_fen * 1_000_000) })}{plan.period_kind !== "none" ? ` · ${t(plan.period_kind === "day" ? "settings.billingDailyLimit" : "settings.billingWeeklyLimit")} ${amount(plan.period_quota_fen * 1_000_000)}` : ""}</option>)}
          </select></label>
          <p className="web-auth-hint">{t("settings.billingAssignPlanDescription")}</p>
          <button className="web-auth-submit" type="button" onClick={() => {
            const plan = subscriptionPlans.find((item) => item.id === selectedAssignmentPlanId && item.active);
            if (plan) setPendingAssignment({ accountId, planId: plan.id, planName: plan.name, currentPlanName: billing.current_subscription?.plan_name ?? t("settings.billingNoCurrentPlan") });
          }} disabled={busy || !selectedAssignmentPlanId}>{busy ? t("settings.billingProcessing") : t("settings.billingAssignPlan")}</button>
          {(billing.current_subscription || billing.upcoming_subscriptions?.length) && <button className="web-auth-danger" type="button" onClick={() => setPendingCancellation(true)} disabled={busy}>{t("settings.billingCancelSubscription")}</button>}
        </div>

        <BillingHistory key={billing.account_id} billing={billing} admin t={t} />
      </> : !accountId ? <p className="web-auth-hint">{t("settings.billingNoAccounts")}</p> : null}
    </section>}
    {feedback && <p className={feedback.kind === "error" ? "web-auth-error" : "web-auth-message"} role={feedback.kind === "error" ? "alert" : "status"}>{feedback.text}</p>}
    {!admin && loading && <p className="web-auth-hint">{t("settings.billingLoading")}</p>}
    {!admin && !loading && !billing && <p className="web-auth-error" role="alert">{feedback?.text ?? t("settings.billingReadFailed")}</p>}
    {pendingAssignment && <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="billing-assignment-title" onClose={() => { if (!busy) setPendingAssignment(null); }}>
      <div className="confirmation-heading"><h2 id="billing-assignment-title">{t("settings.billingAssignPlan")}</h2></div>
      <p>{t("settings.billingAssignPlanConfirm", { current: pendingAssignment.currentPlanName, next: pendingAssignment.planName })}</p>
      <footer>
        <button type="button" onClick={() => setPendingAssignment(null)} disabled={busy}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={() => void assignSubscription()} disabled={busy}>{busy ? t("settings.billingProcessing") : t("settings.billingAssignPlan")}</button>
      </footer>
    </ModalShell>}
    {pendingCancellation && billing && <ModalShell className="conversation-confirmation" role="alertdialog" labelledBy="billing-cancel-subscription-title" onClose={() => { if (!busy) setPendingCancellation(false); }}>
      <div className="confirmation-heading"><h2 id="billing-cancel-subscription-title">{t("settings.billingCancelSubscription")}</h2></div>
      <p>{t("settings.billingCancelSubscriptionConfirm", { account: billing.account_id })}</p>
      <footer>
        <button type="button" onClick={() => setPendingCancellation(false)} disabled={busy}>{t("common.cancel")}</button>
        <button type="button" className="danger" onClick={() => void cancelSubscription()} disabled={busy}>{busy ? t("settings.billingProcessing") : t("settings.billingCancelSubscription")}</button>
      </footer>
    </ModalShell>}
  </section>;
}
