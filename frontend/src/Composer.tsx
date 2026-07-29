import { FormEvent, useEffect, useState } from "react";
import { CircleArrowUp, CircleStop, LoaderCircle, Minimize2 } from "lucide-react";
import type { Profile } from "./api";
import { ContextUsageIndicator } from "./ContextUsageIndicator";
import { ModelPicker } from "./ModelPicker";

type ComposerProps = {
  conversationId: string;
  queueCount: number;
  archived: boolean;
  runActive: boolean;
  compacting: boolean;
  cancelling: boolean;
  canStop: boolean;
  profiles: Profile[];
  modelIdsByProfile: Record<string, string[]>;
  selectedProfileId: string;
  selectedModelId: string;
  contextCapabilityKey: string;
  modelSelectionDisabled: boolean;
  conversationRevision: string;
  onSend: (content: string) => Promise<void>;
  onCompact: () => Promise<void>;
  onCancel: () => void;
  onModelSelect: (profileId: string, modelId: string) => Promise<void>;
};

export function Composer({ conversationId, queueCount, archived, runActive, compacting, cancelling, canStop, profiles, modelIdsByProfile, selectedProfileId, selectedModelId, contextCapabilityKey, modelSelectionDisabled, conversationRevision, onSend, onCompact, onCancel, onModelSelect }: ComposerProps) {
  const [draft, setDraft] = useState("");
  const contextModelKey = `${selectedProfileId}:${selectedModelId}:${contextCapabilityKey}`;

  useEffect(() => { setDraft(""); }, [conversationId]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || archived) return;
    setDraft("");
    void onSend(content);
  }

  return <form className="composer" onSubmit={submit}>
    <div className="composer-status-row">
      <div className="queue-status" role="status">Queue: {queueCount}{queueCount === 1 ? " message" : " messages"}</div>
      <ContextUsageIndicator conversationId={conversationId} draft={draft} conversationRevision={conversationRevision} modelSelectionKey={contextModelKey} />
    </div>
    <div className="composer-input-wrap">
      <textarea value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={archived ? "Restore this chat to continue" : runActive ? "Run active - type to queue a reply" : "Ask about this project..."} disabled={archived} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
      <ModelPicker conversationId={conversationId} profiles={profiles} modelIdsByProfile={modelIdsByProfile} selectedProfileId={selectedProfileId} selectedModelId={selectedModelId} disabled={modelSelectionDisabled} onSelect={onModelSelect} />
      <button type="button" className="composer-btn compact" onClick={() => void onCompact()} disabled={archived || runActive || compacting} title={compacting ? "Compacting context" : "Compact context"} aria-label={compacting ? "Compacting context" : "Compact context"}>{compacting ? <LoaderCircle className="icon-spin" size={20} strokeWidth={1.7} /> : <Minimize2 size={20} strokeWidth={1.7} />}</button>
      {runActive
        ? (cancelling ? <span className="composer-btn cancelling">Stopping...</span> : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title="Stop run" aria-label="Stop run"><CircleStop size={28} strokeWidth={1.5} /></button>)
        : <button type="submit" className="composer-btn send" disabled={!draft.trim() || archived} title="Send message" aria-label="Send message"><CircleArrowUp size={28} strokeWidth={1.5} /></button>}
    </div>
  </form>;
}
