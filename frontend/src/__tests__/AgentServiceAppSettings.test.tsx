import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentServiceAppSettings } from "../AgentServiceAppSettings";

const apiMocks = vi.hoisted(() => ({
  agentServiceApps: vi.fn(),
  saveAgentServiceAppPermissions: vi.fn(),
  agentServiceProjectVisibility: vi.fn(),
  saveAgentServiceProjectVisibility: vi.fn(),
  createAgentServiceApp: vi.fn(),
  rotateAgentServiceAppKey: vi.fn(),
  revokeAgentServiceAppKey: vi.fn(),
  deleteAgentServiceApp: vi.fn(),
}));

vi.mock("../api", () => ({ api: apiMocks }));

describe("AgentServiceAppSettings", () => {
  let clipboardDescriptor: PropertyDescriptor | undefined;
  let secureContextDescriptor: PropertyDescriptor | undefined;
  let execCommandDescriptor: PropertyDescriptor | undefined;

  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.agentServiceProjectVisibility.mockResolvedValue({ show_projects: false });
    apiMocks.saveAgentServiceProjectVisibility.mockImplementation(async (show_projects: boolean) => ({ show_projects }));
    clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    secureContextDescriptor = Object.getOwnPropertyDescriptor(window, "isSecureContext");
    execCommandDescriptor = Object.getOwnPropertyDescriptor(document, "execCommand");
    apiMocks.agentServiceApps.mockResolvedValue({ items: [{
      id: "app_1234abcd5678efgh",
      name: "Test Web App",
      status: "pending",
      credential_prefix: "ha1.app_1234abcd5678efgh.AbCd12",
      created_at: "2026-10-12T00:00:00Z",
      updated_at: "2026-10-12T00:00:00Z",
    }] });
    apiMocks.rotateAgentServiceAppKey.mockResolvedValue({
      app: { id: "app_1234abcd5678efgh", name: "Test Web App", status: "active" },
      api_key: "ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only",
    });
  });

  afterEach(() => {
    if (clipboardDescriptor) Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
    else Reflect.deleteProperty(navigator, "clipboard");
    if (secureContextDescriptor) Object.defineProperty(window, "isSecureContext", secureContextDescriptor);
    else Reflect.deleteProperty(window, "isSecureContext");
    if (execCommandDescriptor) Object.defineProperty(document, "execCommand", execCommandDescriptor);
    else Reflect.deleteProperty(document, "execCommand");
  });

  it("displays the stored credential identifier without implying it is the full key", async () => {
    render(<AgentServiceAppSettings />);

    expect(await screen.findByText((_, element) => element?.tagName === "SMALL" && element.textContent?.includes("应用 ID：app_1234abcd5678efgh"))).toBeInTheDocument();
    expect(screen.getByText((_, element) => element?.tagName === "SMALL" && element.textContent?.includes("密钥标识（仅用于识别）：ha1.app_1234abcd5678efgh.AbCd12"))).toBeInTheDocument();
  });

  it("explicitly grants management only to the selected app", async () => {
    apiMocks.saveAgentServiceAppPermissions.mockResolvedValue({ app: {
      id: "app_1234abcd5678efgh", name: "Test Web App", status: "active", manage_integration: true,
    } });
    render(<AgentServiceAppSettings />);
    const toggle = await screen.findByRole("switch", { name: "管理本应用助手配置：Test Web App" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    await waitFor(() => expect(apiMocks.saveAgentServiceAppPermissions).toHaveBeenCalledWith("app_1234abcd5678efgh", true));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
  });

  it("persists external project visibility and notifies the workspace to refresh", async () => {
    const listener = vi.fn();
    window.addEventListener("hydroagent:external-project-visibility-change", listener);
    render(<AgentServiceAppSettings />);

    const toggle = await screen.findByRole("switch", { name: "工程树显示外接应用" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);

    await waitFor(() => expect(apiMocks.saveAgentServiceProjectVisibility).toHaveBeenCalledWith(true));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    expect(listener).toHaveBeenCalledWith(expect.objectContaining({ detail: { visible: true } }));
    window.removeEventListener("hydroagent:external-project-visibility-change", listener);
  });

  it("copies the actual key through the fallback even when the displayed key is hidden", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("clipboard permission denied"));
    const execCommand = vi.fn(() => {
      expect(document.activeElement).toHaveValue("ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only");
      return true;
    });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    Object.defineProperty(window, "isSecureContext", { configurable: true, value: true });
    Object.defineProperty(document, "execCommand", { configurable: true, value: execCommand });

    render(<AgentServiceAppSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "签发并显示完整密钥" }));
    expect(await screen.findByLabelText("新签发的应用密钥")).toHaveValue(
      "ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only",
    );
    expect(screen.getByLabelText("新签发的应用密钥")).toHaveValue("ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only");
    fireEvent.click(screen.getByRole("button", { name: "隐藏密钥" }));
    expect(screen.getByLabelText("新签发的应用密钥")).toHaveValue("•".repeat("ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only".length));
    fireEvent.click(screen.getByRole("button", { name: "显示密钥" }));
    expect(screen.getByLabelText("新签发的应用密钥")).toHaveValue("ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only");
    fireEvent.click(screen.getByRole("button", { name: "隐藏密钥" }));
    fireEvent.click(screen.getByRole("button", { name: "复制密钥" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "已复制" })).toBeInTheDocument());
    expect(writeText).toHaveBeenCalledWith("ha1.app_1234abcd5678efgh.AbCd12fake-secret-for-test-only");
    expect(execCommand).toHaveBeenCalledWith("copy");

  });

  it("labels the stored prefix clearly and keeps the generated app id automatic", async () => {
    render(<AgentServiceAppSettings />);
    expect(await screen.findByText((_, element) => element?.tagName === "SMALL" && element.textContent?.includes("密钥标识（仅用于识别）：ha1.app_1234abcd5678efgh.AbCd12"))).toBeInTheDocument();
    expect(screen.queryByText(/密钥标识（仅用于识别）：.*…/)).not.toBeInTheDocument();
    expect(screen.getByText(/应用 ID 由系统自动生成/)).toBeInTheDocument();
    expect(screen.getByPlaceholderText("例如：我的 Web 应用")).toBeInTheDocument();
    expect(screen.queryByText(/岩土服务端环境变量/)).not.toBeInTheDocument();
  });

  it("can collapse an issued key and explains that rotation cannot be undone", async () => {
    render(<AgentServiceAppSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "签发并显示完整密钥" }));
    expect(await screen.findAllByRole("button", { name: "关闭" })).toHaveLength(1);
    expect(screen.getByText(/关闭后无法再次显示完整密钥/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关闭" }));
    expect(screen.queryByLabelText("新签发的应用密钥")).not.toBeInTheDocument();
  });

  it("deletes registered apps after confirmation and keeps historical sessions server-side", async () => {
    apiMocks.deleteAgentServiceApp.mockResolvedValue({ id: "app_1234abcd5678efgh", deleted: true });
    render(<AgentServiceAppSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "删除" }));
    const dialog = screen.getByRole("alertdialog", { name: "删除接入应用" });
    expect(dialog).toHaveTextContent("已有历史会话会保留");
    expect(apiMocks.deleteAgentServiceApp).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "确认删除" }));
    await waitFor(() => expect(apiMocks.deleteAgentServiceApp).toHaveBeenCalledWith("app_1234abcd5678efgh"));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("cancels deletion with Cancel or Escape without calling the API", async () => {
    render(<AgentServiceAppSettings />);
    const remove = await screen.findByRole("button", { name: "删除" });
    fireEvent.click(remove);
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /取消|Cancel/ }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    fireEvent.click(remove);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(apiMocks.deleteAgentServiceApp).not.toHaveBeenCalled();
  });

  it("keeps confirmation busy until deletion completes and reports API errors", async () => {
    let rejectDeletion!: (reason: Error) => void;
    apiMocks.deleteAgentServiceApp.mockImplementation(() => new Promise((_, reject) => { rejectDeletion = reject; }));
    render(<AgentServiceAppSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "删除" }));
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    expect(within(screen.getByRole("alertdialog")).getAllByRole("button").every(button => button.hasAttribute("disabled"))).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    rejectDeletion(new Error("删除失败，请重试"));
    expect(await screen.findByRole("alert")).toHaveTextContent("删除失败，请重试");
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });
});
