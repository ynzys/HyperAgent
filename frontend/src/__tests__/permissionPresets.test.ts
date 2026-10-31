import { describe, expect, it } from "vitest";
import { policyMatchesPreset, presetForPolicy } from "../permissionPresets";

describe("permission preset recognition", () => {
  it("recognizes the two Web policies without a custom state", () => {
    const controlled = {
      execution_backend: "filesystem" as const,
      filesystem_read: "interrupt" as const,
      filesystem_write: "interrupt" as const,
      execute: "deny" as const,
      task: "interrupt" as const,
      run_agent_script: "interrupt" as const,
    };
    const fullAccess = {
      execution_backend: "filesystem" as const,
      filesystem_read: "allow" as const,
      filesystem_write: "allow" as const,
      execute: "deny" as const,
      task: "allow" as const,
      run_agent_script: "allow" as const,
    };

    expect(presetForPolicy(controlled)).toBe("controlled");
    expect(presetForPolicy(fullAccess)).toBe("full_access");
  });

  it("keeps desktop preset recognition unchanged", () => {
    expect(policyMatchesPreset({
      execution_backend: "local_shell",
      filesystem_read: "interrupt",
      filesystem_write: "interrupt",
      execute: "interrupt",
    }, "controlled")).toBe(true);
    expect(policyMatchesPreset({
      execution_backend: "local_shell",
      filesystem_read: "allow",
      filesystem_write: "allow",
      execute: "allow",
    }, "full_access")).toBe(true);
  });
});
