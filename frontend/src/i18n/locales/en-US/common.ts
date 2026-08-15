import type { MessageCatalog } from "../../types";

export const common = {
  "common.loading": "Loading...",
  "common.saving": "Saving...",
  "common.save": "Save",
  "common.cancel": "Cancel",
  "common.close": "Close",
  "common.remove": "Remove",
  "common.delete": "Delete",
  "common.refresh": "Refresh",
  "common.copy": "Copy",
  "common.copied": "Copied",
  "common.show": "Show",
  "common.hide": "Hide",
  "common.enabled": "Enabled",
  "common.disabled": "Disabled",
  "common.none": "None",
  "common.unavailable": "Unavailable",
  "common.error": "Error",
  "common.back": "Back",
} as const satisfies MessageCatalog;
