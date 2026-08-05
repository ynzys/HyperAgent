import type { PermissionPolicy, ProjectPermissionPreset } from "./api";

export type PermissionPresetOption = {
  id: ProjectPermissionPreset;
  title: string;
  detail: string;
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
  { id: "chat_only", title: "Chat only", detail: "No project tools are available." },
  { id: "controlled", title: "Controlled access", detail: "Ask before reading or changing project files. Commands and subagents are unavailable." },
  { id: "project_full", title: "Project full access", detail: "Allow project file tools. Commands and subagents are unavailable." },
  { id: "full_access", title: "Full access", detail: "Allow file, command, and subagent tools without approval." },
];

export const PERMISSION_PRESET_LABELS = Object.fromEntries(
  PERMISSION_PRESETS.map((preset) => [preset.id, preset.title]),
) as Record<ProjectPermissionPreset, string>;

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
