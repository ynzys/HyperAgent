import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { App } from "../App";

vi.mock("../product", async (importOriginal) => ({ ...await importOriginal<typeof import("../product")>(), IS_WEB_MODE: true }));
afterEach(() => { vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

it("opens mail reset links before session auto-login can navigate to the workspace", () => {
  window.history.replaceState(null, "", "/#/reset-password?token=mail-token");
  const me = vi.spyOn(api.webAuth, "me");
  render(<App />);
  expect(screen.getByRole("heading", { name: "重置密码" })).toBeInTheDocument();
  expect(screen.getByLabelText("新密码")).toBeInTheDocument();
  expect(me).not.toHaveBeenCalled();
});
