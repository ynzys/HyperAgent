import { CircleDashed, Eye, EyeOff } from "lucide-react";
import type { McpServerDescriptor, VisionInputState } from "./api";
import type { MessageKey } from "./i18n";

/** The three answers a model can have about image input, in control order. */
export const VISION_STATES: VisionInputState[] = ["supported", "unsupported", "unknown"];

/** One shape per state, so a state is never told apart by colour alone. */
export const VISION_STATE_ICONS: Record<VisionInputState, typeof Eye> = {
  supported: Eye,
  unsupported: EyeOff,
  unknown: CircleDashed,
};

const VISION_STATE_LABEL_KEYS: Record<VisionInputState, MessageKey> = {
  supported: "chat.visionStateSupported",
  unsupported: "chat.visionStateUnsupported",
  unknown: "chat.visionStateUnknown",
};

const VISION_STATE_HINT_KEYS: Record<VisionInputState, MessageKey> = {
  supported: "chat.visionStateSupportedHint",
  unsupported: "chat.visionStateUnsupportedHint",
  unknown: "chat.visionStateUnknownHint",
};

type Translate = (key: MessageKey, values?: Record<string, string | number>) => string;

export function visionStateLabel(t: Translate, state: VisionInputState) {
  return t(VISION_STATE_LABEL_KEYS[state]);
}

export function visionStateHint(t: Translate, state: VisionInputState) {
  return t(VISION_STATE_HINT_KEYS[state]);
}

/** An icon-only control still names the state it is about to set. */
export function visionStateOptionTitle(t: Translate, state: VisionInputState) {
  return t("chat.visionStateOptionTitle", { state: visionStateLabel(t, state), hint: visionStateHint(t, state) });
}

/**
 * Whether this session can recognize an image at all.
 *
 * A model that takes images recognizes them itself. Anything else needs an MCP
 * tool the Runtime can hand the image to, so the entry stays closed without one
 * instead of producing a turn that cannot see anything.
 */
export function canRecognizeImages(visionState: VisionInputState, visionMcpCount: number) {
  return visionState === "supported" || visionMcpCount > 0;
}

/** The reference the composer selects a server by, which the catalog must match. */
export function mcpServerRef(server: Pick<McpServerDescriptor, "scope" | "server_id">) {
  return `mcp:${server.scope}:${server.server_id}`;
}

/**
 * How many of this session's selected servers are declared as the image one.
 *
 * A server only counts when a Run would really load it, so a disabled, untrusted or
 * failing server never opens the entry.
 */
export function selectedVisionMcpCount(selectedRefs: string[], servers: McpServerDescriptor[]) {
  const visionRefs = new Set(
    servers
      .filter((server) => server.vision && server.status === "ready" && server.enabled && server.trusted)
      .map(mcpServerRef),
  );
  return selectedRefs.filter((ref) => visionRefs.has(ref)).length;
}
