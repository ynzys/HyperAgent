import type { ModelCapability } from "./api";

export function modelCapabilityVersionKey(profileId: string, modelId: string, capability?: ModelCapability) {
  return JSON.stringify([
    profileId,
    modelId,
    capability?.context_window ?? null,
    capability?.vision_state ?? "unknown",
    capability?.source ?? null,
    capability?.updated_at ?? null,
  ]);
}
