import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { App } from "../App";
import { api, type WebAccount } from "../api";

const adminAccount = {
  id: "admin-1",
  login: "admin",
  email: "admin@example.test",
  display_name: "Administrator",
  role: "admin",
  status: "active",
  email_verified: true,
  api_enabled: true,
  mfa_enabled: false,
} satisfies WebAccount;

const memberAccount = { ...adminAccount, id: "member-1", login: "member", role: "user" } satisfies WebAccount;

vi.mock("../product", async (original) => ({
  ...await original<typeof import("../product")>(),
  IS_WEB_MODE: true,
}));

vi.mock("../WebAuthGate", () => ({
  WebAuthGate: ({ onAuthenticated }: { onAuthenticated: (account: WebAccount) => void }) => <div>
    <button type="button" onClick={() => onAuthenticated(adminAccount)}>Enter as administrator</button>
    <button type="button" onClick={() => onAuthenticated(memberAccount)}>Enter as member</button>
  </div>,
}));

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
});

it("prompts Web administrators to configure a model when none exists", async () => {
  vi.spyOn(api, "projects").mockResolvedValue([]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Enter as administrator" }));

  await waitFor(() => expect(document.querySelector(".runtime-startup")).not.toBeInTheDocument());
  expect(await screen.findByText(/No language model is configured yet/)).toBeInTheDocument();
});

it("does not prompt regular Web users to configure the service model", async () => {
  vi.spyOn(api, "projects").mockResolvedValue([]);
  vi.spyOn(api, "profiles").mockResolvedValue([]);

  render(<App />);
  fireEvent.click(screen.getByRole("button", { name: "Enter as member" }));

  expect(await screen.findByText("Create or open a project first, then create a chat inside it.")).toBeInTheDocument();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});
