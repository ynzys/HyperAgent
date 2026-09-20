import { CircleDashed, Eye, EyeOff } from "lucide-react";
import type { VisionInputState } from "./api";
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
 * Only a model stated to accept images recognizes them directly. An unknown
 * capability is treated as unsupported at the input boundary, so the entry stays
 * closed without an explicitly supported model.
 */
export function canRecognizeImages(visionState: VisionInputState) {
  return visionState === "supported";
}
