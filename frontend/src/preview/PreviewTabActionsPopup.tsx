import { useEffect, useRef, useState } from "react";
import { Globe, ListX, PenTool, TerminalSquare, X } from "lucide-react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useI18n } from "../i18n";
import "./PreviewRail.css";

type PreviewTabActionsOptions = {
  theme: string;
  accent: string;
  sessionId: string;
  hasProject: boolean;
  hasTabs: boolean;
};

function readInitialOptions(): PreviewTabActionsOptions {
  const query = new URLSearchParams(window.location.search);
  return {
    theme: query.get("theme") === "light" ? "light" : "dark",
    accent: query.get("accent") || "neutral",
    sessionId: query.get("sessionId") || "",
    hasProject: query.get("hasProject") === "true",
    hasTabs: query.get("hasTabs") === "true",
  };
}

export function PreviewTabActionsPopup() {
  const { t } = useI18n();
  const [options, setOptions] = useState(readInitialOptions);
  const firstActionRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    let disposed = false;
    let unlisten: (() => void) | undefined;
    void listen<PreviewTabActionsOptions>("preview-tab-actions-options", (event) => setOptions(event.payload))
      .then((cleanup) => {
        if (disposed) cleanup();
        else unlisten = cleanup;
      });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    firstActionRef.current?.focus();
  }, []);

  function select(action: string) {
    void invoke("preview_tab_actions_popup_select", { action, sessionId: options.sessionId }).catch(() => undefined);
  }

  return <main className="shell preview-tab-actions-popup-surface" data-theme={options.theme} data-accent={options.accent}>
    <div className="resource-tab-actions-menu native-preview-tab-actions-menu" role="menu" aria-label={t("preview.tabActions")}>
      <button ref={firstActionRef} type="button" role="menuitem" onClick={() => select("open-web")}><Globe size={15} aria-hidden="true" />{t("preview.openWebPage")}</button>
      <button type="button" role="menuitem" onClick={() => select("open-terminal")} disabled={!options.hasProject}><TerminalSquare size={15} aria-hidden="true" />{t("preview.openTerminal")}</button>
      <button type="button" role="menuitem" onClick={() => select("new-canvas")} disabled={!options.hasProject}><PenTool size={15} aria-hidden="true" />{t("preview.newCanvas")}</button>
      <div className="resource-tab-actions-separator" />
      <button type="button" role="menuitem" className="danger" onClick={() => select("close-all")} disabled={!options.hasTabs}><ListX size={15} aria-hidden="true" />{t("preview.closeAllTabs")}</button>
      <div className="resource-tab-actions-separator" />
      <button type="button" role="menuitem" onClick={() => { void invoke("preview_tab_actions_popup_close", { sessionId: options.sessionId }).catch(() => undefined); }}><X size={15} aria-hidden="true" />{t("common.cancel")}</button>
    </div>
  </main>;
}
