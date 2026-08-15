import type { PermissionPolicy, ProjectPermissionPreset } from "./api";

export type PermissionPresetOption = {
  id: ProjectPermissionPreset;
};

export const PERMISSION_PRESET_POLICIES: Record<ProjectPermissionPreset, PermissionPolicy> = {
  chat_only: {
    execution_backend: "filesystem",
    filesystem_read: "deny",
    filesystem_write: "deny",
    execute: "deny",
  },
  controlled: {
    execution_backend: "filesystem",
    filesystem_read: "interrupt",
    filesystem_write: "interrupt",
    execute: "deny",
  },
  project_full: {
    execution_backend: "filesystem",
    filesystem_read: "allow",
    filesystem_write: "allow",
    execute: "deny",
  },
  full_access: {
    execution_backend: "local_shell",
    filesystem_read: "allow",
    filesystem_write: "allow",
    execute: "allow",
  },
};

export const PERMISSION_PRESETS: PermissionPresetOption[] = [
  { id: "chat_only" },
  { id: "controlled" },
  { id: "project_full" },
  { id: "full_access" },
];

export function policyMatchesPreset(policy: PermissionPolicy, preset: ProjectPermissionPreset) {
  const expected = PERMISSION_PRESET_POLICIES[preset];
  return policy.execution_backend === expected.execution_backend
    && policy.filesystem_read === expected.filesystem_read
    && policy.filesystem_write === expected.filesystem_write
    && policy.execute === expected.execute;
}

export function presetForPolicy(policy: PermissionPolicy): ProjectPermissionPreset | null {
  for (const preset of PERMISSION_PRESETS) {
    if (policyMatchesPreset(policy, preset.id)) return preset.id;
  }
  return null;
}
