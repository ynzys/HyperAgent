import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { I18nProvider } from "./i18n";
import { PreviewTabActionsPopup } from "./preview/PreviewTabActionsPopup";
import "./styles.css";
import "./Composer.css";
import "./Workbench.css";
import "./Sidebar.css";
import "./Transcript.css";

const isPreviewTabActionsPopup = new URLSearchParams(window.location.search).has("previewTabActionsPopup");
if (isPreviewTabActionsPopup) {
  document.documentElement.classList.add("preview-tab-actions-popup-document");
  document.body.classList.add("preview-tab-actions-popup-document");
}

createRoot(document.getElementById("root")!).render(
  <StrictMode><I18nProvider>{isPreviewTabActionsPopup ? <PreviewTabActionsPopup /> : <App />}</I18nProvider></StrictMode>,
);
