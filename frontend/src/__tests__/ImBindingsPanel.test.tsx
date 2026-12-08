import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type ImBinding, type ImDiscoveredEndpoint, type ImEndpoint, type Run } from "../api";
import { ImBindingsPanel } from "../ImBindingsPanel";
import { I18nProvider } from "../i18n";
import { LOCALE_STORAGE_KEY } from "../i18n/locale-resolver";

const conversationId = "conversation-1";

function endpoint(subjectId: string, displayName: string, overrides: Partial<ImEndpoint> = {}): ImEndpoint {
  return {
    provider: "feishu",
    channel_id: "bot-local",
    channel_name: "产品助手",
    subject_type: "group",
    subject_id: subjectId,
    display_name: displayName,
    ...overrides,
  };
}

function endpointKey(item: ImEndpoint) {
  return JSON.stringify([item.provider, item.channel_id, item.subject_type, item.subject_id]);
}

function binding(item: ImEndpoint, id = conversationId): ImBinding {
  return {
    endpoint: item,
    conversation_id: id,
    generation: 1,
    state: "active",
    bound_at: "2026-09-23T00:00:00Z",
  };
}

function discovered(item: ImEndpoint, current: ImBinding | null = null, title: string | null = null, joinError: string | null = null): ImDiscoveredEndpoint {
  return {
    endpoint_key: endpointKey(item),
    endpoint: item,
    binding: current,
    binding_conversation_title: title,
    join_error: joinError,
  };
}

function renderPanel(bindings: ImBinding[] = [], canBind = true, run: Parameters<typeof ImBindingsPanel>[0]["run"] = null) {
  const onBindingsChanged = vi.fn(async () => {});
  const view = render(<I18nProvider><ImBindingsPanel
    conversationId={conversationId}
    canBind={canBind}
    bindings={bindings}
    run={run}
    onBindingsChanged={onBindingsChanged}
  /></I18nProvider>);
  return { ...view, onBindingsChanged };
}

beforeEach(() => window.localStorage.setItem(LOCALE_STORAGE_KEY, "en-US"));
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

describe("ImBindingsPanel", () => {
  it("blocks binding while the current Run is active", () => {
    renderPanel([], true, { id: "run-active", status: "waiting_approval" } as Run);

    expect(screen.queryByRole("button", { name: "Bind IM endpoint" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send and bind recipient" })).not.toBeInTheDocument();
    expect(screen.getByText("Wait for the current Run to finish before binding IM.")).toBeInTheDocument();
  });

  it("lists discovered unbound endpoints and binds the selected endpoint", async () => {
    const room = endpoint("room-1", "Product room");
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(room)] });
    const bind = vi.spyOn(api, "bindImEndpoint").mockResolvedValue({
      snapshot: { conversation_id: conversationId, revision: 1, bindings: [binding(room)] },
      join_status: "delivered",
      error: null,
    });
    const { onBindingsChanged } = renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "Bind IM endpoint" }));
    expect(await screen.findByText("Product room")).toBeInTheDocument();
    expect(screen.getByText("Feishu · 产品助手 · Group")).toBeInTheDocument();
    expect(screen.queryByText(/bot-local/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Bind$/ }));

    await waitFor(() => expect(bind).toHaveBeenCalledWith(conversationId, endpointKey(room)));
    await waitFor(() => expect(onBindingsChanged).toHaveBeenCalledWith(conversationId));
  });

  it("formats bound direct and group endpoints with the channel and bot name once", () => {
    const group = endpoint("room-1", "飞书群 · Product room");
    const direct = endpoint("user-1", "飞书 · Alice", { subject_type: "direct", channel_name: "HyperAgent2" });
    renderPanel([binding(group), binding(direct)]);

    expect(screen.getByText("Feishu · Product room · Group · 产品助手")).toBeInTheDocument();
    expect(screen.getByText("Feishu · Alice · Direct · HyperAgent2")).toBeInTheDocument();
  });

  it("uses enriched discovered metadata when the binding snapshot is stale", async () => {
    const stale = endpoint("room-2", "飞书群聊 05879f521e12", { channel_name: null });
    const enriched = endpoint("room-2", "飞书群 · 公司服务器_群", { channel_name: "feishu-HyperAgent" });
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(enriched, binding(stale))] });
    renderPanel([binding(stale)]);

    expect(await screen.findByText("Feishu · 公司服务器_群 · Group · feishu-HyperAgent")).toBeInTheDocument();
    expect(screen.queryByText(/05879f521e12/)).not.toBeInTheDocument();
  });

  it("shows an endpoint's current location and disables binding it elsewhere", async () => {
    const room = endpoint("room-2", "Operations room");
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(room, binding(room, "conversation-elsewhere"), "Other chat")] });
    renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "Bind IM endpoint" }));

    expect(await screen.findByText("Bound to “Other chat”")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Already bound" })).toBeDisabled();
  });

  it("offers individual and all-endpoint unbind actions", async () => {
    const first = endpoint("room-3", "Product room");
    const second = endpoint("room-4", "Support room");
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(first, binding(first)), discovered(second, binding(second))] });
    const unbind = vi.spyOn(api, "unbindImEndpoint").mockResolvedValue({
      removed: 1,
      snapshot: { conversation_id: conversationId, revision: 2, bindings: [] },
    });
    renderPanel([binding(first), binding(second)], false);

    fireEvent.click(screen.getByRole("button", { name: "Unbind Product room" }));
    await waitFor(() => expect(unbind).toHaveBeenCalledWith(conversationId, endpointKey(first)));

    fireEvent.click(screen.getByRole("button", { name: "Unbind all" }));
    await waitFor(() => expect(unbind).toHaveBeenCalledWith(conversationId));
  });

  it("keeps a failed join visible and lets the operator retry it", async () => {
    const room = endpoint("room-5", "Planning room");
    vi.spyOn(api, "imEndpoints")
      .mockResolvedValueOnce({ endpoints: [discovered(room, binding(room), null, "temporary network error")] })
      .mockResolvedValueOnce({ endpoints: [discovered(room, binding(room))] });
    const retry = vi.spyOn(api, "retryImJoin").mockResolvedValue({
      endpoint_key: endpointKey(room),
      join_status: "delivered",
      error: null,
    });
    renderPanel([binding(room)], false);

    expect(await screen.findByText(/Join notice or context delivery failed: temporary network error/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry join notice" }));

    await waitFor(() => expect(retry).toHaveBeenCalledWith(conversationId, endpointKey(room)));
    await waitFor(() => expect(screen.queryByText(/temporary network error/)).not.toBeInTheDocument());
  });

  it("does not offer bind controls for archived conversations", async () => {
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [] });
    renderPanel([], false);

    expect(screen.queryByRole("button", { name: "Bind IM endpoint" })).not.toBeInTheDocument();
  });

  it("shows the latest visible delivery result for each endpoint", async () => {
    const room = endpoint("room-6", "Launch room");
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(room, binding(room))] });
    vi.spyOn(api, "imRunDeliveries").mockResolvedValue({ deliveries: [{
      conversation_id: conversationId,
      endpoint_key: endpointKey(room),
      generation: 1,
      kind: "assistant_delta",
      status: "failed",
      error: "fake transport offline",
      created_at: "2026-09-23T00:00:00Z",
    }] });
    renderPanel([binding(room)], false, {
      id: "run-1",
      trigger_message_id: "message-1",
      status: "failed",
      sequence: 1,
      capability_summary: null,
      side_effect_event_count: 0,
    });

    expect(await screen.findByText("Recent delivery results")).toBeInTheDocument();
    expect(screen.getByText("Agent reply")).toBeInTheDocument();
    expect(screen.getByText("Delivery failed")).toBeInTheDocument();
    expect(screen.getByText("fake transport offline")).toBeInTheDocument();
  });

  it("shows an in-progress delivery without treating it as an invalid response", async () => {
    const room = endpoint("room-7", "Launch room");
    vi.spyOn(api, "imEndpoints").mockResolvedValue({ endpoints: [discovered(room, binding(room))] });
    vi.spyOn(api, "imRunDeliveries").mockResolvedValue({ deliveries: [{
      conversation_id: conversationId,
      endpoint_key: endpointKey(room),
      generation: 1,
      kind: "assistant_delta",
      status: "pending",
      error: null,
      created_at: "2026-09-23T00:00:00Z",
    }] });
    renderPanel([binding(room)], false, {
      id: "run-2",
      trigger_message_id: "message-1",
      status: "running",
      sequence: 1,
      capability_summary: null,
      side_effect_event_count: 0,
    });

    expect(await screen.findByText("Recent delivery results")).toBeInTheDocument();
    expect(screen.getByText("Delivering")).toBeInTheDocument();
    expect(screen.queryByText(/invalid IM delivery response/)).not.toBeInTheDocument();
  });

  it("sends a first message and binds a selected Feishu recipient", async () => {
    vi.spyOn(api, "imChannels").mockResolvedValue({ channels: [{
      provider: "feishu",
      channel_id: "bot-local",
      name: "产品助手",
      app_id: "cli_bot_local",
      enabled: true,
      app_secret_configured: true,
      status: "running",
      status_error: null,
      discovered_endpoint_count: 0,
      updated_at: "2026-09-23T00:00:00Z",
    }] });
    vi.spyOn(api, "imFeishuRecipients").mockResolvedValue({
      provider: "feishu",
      channel_id: "bot-local",
      recipients: [{ subject_id: "ou_alice", subject_type: "direct", display_name: "Alice", email: "alice@example.com", department_ids: [] }],
    });
    const proactiveBind = vi.spyOn(api, "proactiveBindImEndpoint").mockResolvedValue({
      endpoint: endpoint("ou_alice", "Alice", { subject_type: "direct", display_name: "Alice" }),
      binding: binding(endpoint("ou_alice", "Alice", { subject_type: "direct", display_name: "Alice" })),
      transferred: false,
      previous_conversation_id: null,
    });
    const { onBindingsChanged } = renderPanel();

    fireEvent.click(screen.getByRole("button", { name: "Send and bind recipient" }));
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Alice/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "First message" }), { target: { value: "hello Alice" } });
    fireEvent.click(screen.getByRole("button", { name: "Send and bind" }));

    await waitFor(() => expect(proactiveBind).toHaveBeenCalledWith(conversationId, {
      channel_id: "bot-local",
      subject_type: "direct",
      subject_id: "ou_alice",
      display_name: "Alice",
      text: "hello Alice",
    }));
    await waitFor(() => expect(onBindingsChanged).toHaveBeenCalledWith(conversationId));
  });
});
