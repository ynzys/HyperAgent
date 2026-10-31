import type { PermissionPolicy, ProjectPermissionPreset } from "./api";

export type PermissionPresetOption = {
  id: ProjectPermissionPreset;
};

export const PERMISSION_PRESET_POLICIES: Record<ProjectPermissionPreset, PermissionPolicy> = {
  controlled: {
    execution_backend: "local_shell",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "interrupt",
  },
  full_access: {
    execution_backend: "local_shell",
    filesystem_read: "allow",
    filesystem_write: "allow",
    execute: "allow",
  },
};

const WEB_PERMISSION_PRESET_POLICIES: Record<ProjectPermissionPreset, PermissionPolicy> = {
  controlled: {
    execution_backend: "filesystem",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "deny",
    task: "interrupt",
    run_agent_script: "interrupt",
  },
  full_access: {
    execution_backend: "filesystem",
    filesystem_read: "allow",
    filesystem_write: "allow",
    execute: "deny",
    task: "allow",
    run_agent_script: "allow",
  },
};

export const PERMISSION_PRESETS: PermissionPresetOption[] = [
  { id: "controlled" },
  { id: "full_access" },
];

export function policyMatchesPreset(policy: PermissionPolicy, preset: ProjectPermissionPreset) {
  const expected = policy.execution_backend === "filesystem"
    ? WEB_PERMISSION_PRESET_POLICIES[preset]
    : PERMISSION_PRESET_POLICIES[preset];
  return policy.execution_backend === expected.execution_backend
    && policy.filesystem_read === expected.filesystem_read
    && policy.filesystem_write === expected.filesystem_write
    && policy.execute === expected.execute
    && (expected.task === undefined || policy.task === expected.task)
    && (expected.run_agent_script === undefined || policy.run_agent_script === expected.run_agent_script);
}

export function presetForPolicy(policy: PermissionPolicy): ProjectPermissionPreset | null {
  for (const preset of PERMISSION_PRESETS) {
    if (policyMatchesPreset(policy, preset.id)) return preset.id;
  }
  return null;
}
