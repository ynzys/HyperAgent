import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api";

describe("web API validation errors", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows FastAPI field validation details and sends the complete all-Agent approval", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ csrf_token: "csrf-token" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        detail: [
          { loc: ["body", "allowed_agents"], msg: "Input should be a valid list", type: "list_type" },
          { loc: ["body", "monthly_quota"], msg: "Input should be greater than or equal to 0", type: "greater_than_equal" },
        ],
      }), { status: 422 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.webAuth.reviewPermission("request-1", true, {
      all_agents: true,
      allowed_agents: [],
      allowed_models: [],
      monthly_quota: 0,
      concurrency_limit: 1,
    })).rejects.toMatchObject({
      message: "body.allowed_agents: Input should be a valid list；body.monthly_quota: Input should be greater than or equal to 0",
      status: 422,
    });

    const request = fetchMock.mock.calls[1]?.[1] as RequestInit;
    expect(JSON.parse(String(request.body))).toEqual({
      approved: true,
      all_agents: true,
      allowed_agents: [],
      allowed_models: [],
      monthly_quota: 0,
      concurrency_limit: 1,
    });
  });
});
