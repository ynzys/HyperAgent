import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { ArrowLeft, Bookmark, BookmarkPlus, Download, FileUp, MoreHorizontal, Upload } from "lucide-react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { IS_WEB_MODE, viteEnvName } from "./product";
import type { ModelProvider, ReasoningLevelOption, RequestProtocol } from "./api";
import { BUILT_IN_TEMPLATE_NAME_KEYS, isValidReasoningLevels, isBuiltInReasoningTemplate, type ReasoningTemplate } from "./ReasoningTemplateManager";
import { useI18n } from "./i18n";

type ReasoningLevelActionsMenuProps = {
  levels: ReasoningLevelOption[];
  provider: ModelProvider;
  requestProtocol: RequestProtocol;
  templates: ReasoningTemplate[];
  canManageTemplates: boolean;
  onImportTemplate: (template: ReasoningTemplate) => void;
  onImportLevels: (levels: ReasoningLevelOption[]) => void;
  onManageTemplates: () => void;
  onSaveAsTemplate: () => void;
};

const LEVELS_FILE_FORMAT = "hydroagent.reasoning-levels";
const IS_MOBILE_APP = import.meta.env[viteEnvName("MOBILE_APP")] === "true";
export function ReasoningLevelActionsMenu({ levels, provider, requestProtocol, templates, canManageTemplates, onImportTemplate, onImportLevels, onManageTemplates, onSaveAsTemplate }: ReasoningLevelActionsMenuProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [showTemplates, setShowTemplates] = useState(false);
  const [importError, setImportError] = useState("");
  const [opensUp, setOpensUp] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const levelsFileInputRef = useRef<HTMLInputElement>(null);
  const compatibleTemplates = templates.filter((template) => template.provider === provider && template.request_protocol === requestProtocol);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (event.target instanceof Node && !containerRef.current?.contains(event.target)) closeMenu();
    }
    function onKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        if (showTemplates) setShowTemplates(false);
        else closeMenu();
      }
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, showTemplates]);

  useEffect(() => {
    if (open) containerRef.current?.querySelector<HTMLButtonElement>("[role=menuitem]:not(:disabled)")?.focus();
  }, [open, showTemplates]);

  function closeMenu() {
    setOpen(false);
    setShowTemplates(false);
    setImportError("");
  }

  function downloadLevels(content: string) {
    const url = URL.createObjectURL(new Blob([content], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "reasoning-levels.json";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function exportLevels() {
    if (!isValidReasoningLevels(levels)) {
      setImportError(t("settings.reasoningLevelsExportInvalid"));
      return;
    }
    const content = JSON.stringify({
      format: LEVELS_FILE_FORMAT,
      version: 1,
      provider,
      request_protocol: requestProtocol,
      levels,
    }, null, 2);
    try {
      if (!IS_WEB_MODE && isTauri()) {
        const saved = await invoke<boolean>("export_json_file", {
          fileName: "reasoning-levels.json",
          title: t("settings.exportReasoningLevelsFile"),
          content,
        });
        if (!saved) { closeMenu(); return; }
      } else {
        downloadLevels(content);
      }
      closeMenu();
    } catch (reason) {
      setImportError((reason as Error).message || t("settings.reasoningLevelsExportFailed"));
    }
  }

  async function importLevelsFile(file: File) {
    setImportError("");
    try {
      const parsed: unknown = JSON.parse(await file.text());
      if (!parsed || typeof parsed !== "object") throw new Error("invalid");
      const data = parsed as { format?: unknown; version?: unknown; provider?: unknown; request_protocol?: unknown; levels?: unknown };
      if (data.format !== LEVELS_FILE_FORMAT || data.version !== 1
        || data.provider !== provider || data.request_protocol !== requestProtocol
        || !isValidReasoningLevels(data.levels)) throw new Error("invalid");
      onImportLevels(data.levels);
      closeMenu();
    } catch {
      setImportError(t("settings.reasoningLevelsFileInvalid"));
    } finally {
      if (levelsFileInputRef.current) levelsFileInputRef.current.value = "";
    }
  }

  function handleMenuKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp" && event.key !== "Home" && event.key !== "End") return;
    const items = Array.from(containerRef.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]:not(:disabled)") || []);
    if (!items.length) return;
    event.preventDefault();
    const currentIndex = items.indexOf(document.activeElement as HTMLButtonElement);
    const nextIndex = event.key === "Home" ? 0
      : event.key === "End" ? items.length - 1
        : (currentIndex + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[nextIndex].focus();
  }

  return <div className="reasoning-level-actions-menu" ref={containerRef}>
    <input
      ref={levelsFileInputRef}
      className="reasoning-levels-file-input"
      type="file"
      accept=".json,application/json"
      aria-label={t("settings.importReasoningLevelsFile")}
      onChange={(event) => { const file = event.target.files?.[0]; if (file) void importLevelsFile(file); }}
    />
    <button
      type="button"
      className="reasoning-level-actions-trigger"
      aria-label={t("settings.reasoningLevelActions")}
      aria-haspopup="menu"
      aria-expanded={open}
      title={t("settings.reasoningLevelActions")}
      onClick={(event) => {
        if (!open) setOpensUp(event.currentTarget.getBoundingClientRect().top > window.innerHeight * 0.55);
        setOpen((current) => !current);
        setShowTemplates(false);
      }}
    ><MoreHorizontal size={17} aria-hidden="true" /></button>
    {open && <div className={"reasoning-level-actions-popover" + (opensUp ? " opens-up" : "")} role="menu" aria-label={showTemplates ? t("settings.reasoningTemplates") : t("settings.reasoningLevelActions")} onKeyDown={handleMenuKeyDown}>
      {showTemplates ? <>
        <button type="button" role="menuitem" className="reasoning-level-menu-back" onClick={() => setShowTemplates(false)}><ArrowLeft size={15} aria-hidden="true" />{t("settings.backToReasoningActions")}</button>
        {compatibleTemplates.length ? compatibleTemplates.map((template) => {
          const builtInNameKey = BUILT_IN_TEMPLATE_NAME_KEYS[template.id as keyof typeof BUILT_IN_TEMPLATE_NAME_KEYS];
          return <button key={template.id} type="button" role="menuitem" className="reasoning-level-template-option" onClick={() => { onImportTemplate(template); closeMenu(); }}>
            <span>{builtInNameKey ? t(builtInNameKey) : template.name}</span><small>{t(isBuiltInReasoningTemplate(template) ? "settings.builtInTemplateBadge" : "settings.customTemplateBadge")} · {t("settings.reasoningTemplateLevelCount", { count: template.levels.length })}</small>
          </button>;
        }) : <div className="reasoning-level-menu-empty">{t("settings.noCompatibleReasoningTemplates")}</div>}
      </> : <>
        {canManageTemplates && !IS_MOBILE_APP && <button type="button" role="menuitem" onClick={() => { closeMenu(); onManageTemplates(); }}><Bookmark size={15} aria-hidden="true" />{t(compatibleTemplates.length ? "settings.manageReasoningTemplates" : "settings.addReasoningTemplate")}</button>}
        <button type="button" role="menuitem" onClick={() => setShowTemplates(true)}><Upload size={15} aria-hidden="true" />{t("settings.importReasoningTemplateToProfile")}</button>
        {canManageTemplates && !IS_MOBILE_APP && <>
          <button type="button" role="menuitem" onClick={() => { closeMenu(); onSaveAsTemplate(); }} disabled={!levels.length}><BookmarkPlus size={15} aria-hidden="true" />{t("settings.saveReasoningLevelsAsTemplate")}</button>
          <button type="button" role="menuitem" onClick={() => levelsFileInputRef.current?.click()}><FileUp size={15} aria-hidden="true" />{t("settings.importReasoningLevelsFile")}</button>
          <button type="button" role="menuitem" onClick={() => void exportLevels()}><Download size={15} aria-hidden="true" />{t("settings.exportReasoningLevelsFile")}</button>
        </>}
        {importError && <div className="reasoning-level-menu-error" role="alert">{importError}</div>}
      </>}
    </div>}
  </div>;
}
