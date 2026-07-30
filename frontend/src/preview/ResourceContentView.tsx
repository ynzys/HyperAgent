import { ExternalLink, FileWarning, Globe2 } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { resourceKind, type ResourceTab } from "./resource-types";

type ResourceContentViewProps = {
  projectId: string;
  tab: ResourceTab | null;
  content: string;
  loading: boolean;
  error: string | null;
  editing: boolean;
  onContentChange: (value: string) => void;
  onOpenExternal: () => void;
};

type WebContentViewProps = {
  tabId: string;
  title: string;
  url: string;
  active: boolean;
  reloadKey: number;
  zoom: number;
  sandbox: string;
};

export function WebContentView({ tabId, title, url, active, reloadKey, zoom, sandbox }: WebContentViewProps) {
  const frameScale = `${zoom}`;
  const frameSize = `${100 / zoom}%`;
  return <div className={`resource-web${active ? "" : " resource-content-hidden"}`} aria-hidden={!active}>{url ? <iframe key={`${tabId}:${reloadKey}`} title={title} src={url} sandbox={sandbox} style={{ width: frameSize, height: frameSize, transform: `scale(${frameScale})` }} /> : <div className="resource-empty"><Globe2 size={24} /><strong>Enter a web address</strong><span>Some sites block embedded pages. Use Open externally when needed.</span></div>}</div>;
}

export function ResourceContentView({ projectId, tab, content, loading, error, editing, onContentChange, onOpenExternal }: ResourceContentViewProps) {
  if (!tab) return <div className="resource-empty"><Globe2 size={24} /><strong>Select a local file</strong><span>Opened files and web pages stay available as tabs here.</span></div>;
  if (tab.kind === "web") return null;
  const kind = resourceKind(tab.path);
  const blobUrl = api.resourceBlobUrl(projectId, tab.path);
  if (kind === "image") return <div className="resource-media"><img src={blobUrl} alt={tab.name} /></div>;
  if (kind === "audio") return <div className="resource-media"><audio controls src={blobUrl}>Audio preview is unavailable.</audio></div>;
  if (kind === "video") return <div className="resource-media"><video controls src={blobUrl}>Video preview is unavailable.</video></div>;
  if (kind === "pdf") return <iframe className="resource-pdf" title={tab.name} src={blobUrl} />;
  if (kind === "office" || kind === "unknown") return <div className="resource-empty"><FileWarning size={24} /><strong>{kind === "office" ? "Open this Office document externally" : "Preview unavailable for this file type"}</strong><span>{kind === "office" ? "Office editing and high-fidelity rendering use your local desktop application." : "Use the system application to inspect this resource."}</span><button type="button" onClick={onOpenExternal}><ExternalLink size={15} /> Open externally</button></div>;
  if (loading) return <div className="resource-empty">Loading file...</div>;
  if (error) return <div className="resource-empty"><FileWarning size={24} /><strong>Unable to load this file</strong><span>{error}</span></div>;
  if (editing) return <textarea className="resource-editor" aria-label={`Edit ${tab.name}`} value={content} onChange={(event) => onContentChange(event.target.value)} spellCheck={false} />;
  if (kind === "markdown") return <article className="resource-markdown"><ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown></article>;
  return <pre className="resource-text"><code>{content}</code></pre>;
}
