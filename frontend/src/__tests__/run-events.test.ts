import { describe, expect, it } from "vitest";
import { parseRunEventFrame } from "../run-events";

describe("parseRunEventFrame", () => {
  it("parses sequenced assistant delta frames from the Runtime SSE payload", () => {
    expect(parseRunEventFrame("assistant_delta", {
      kind: "assistant_delta",
      sequence: 7,
      payload: { text: "hello" },
    })).toEqual({
      kind: "assistant_delta",
      sequence: 7,
      payload: { text: "hello" },
    });
  });

  it("normalizes the terminal end frame", () => {
    expect(parseRunEventFrame("end", {})).toEqual({ kind: "end", sequence: null, payload: {} });
  });

  it("rejects unknown or malformed frames", () => {
    expect(parseRunEventFrame("mystery", { payload: {} })).toBeNull();
    expect(parseRunEventFrame("assistant_delta", "not-an-object")).toBeNull();
  });
});
