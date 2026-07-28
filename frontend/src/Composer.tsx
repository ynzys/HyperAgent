import { FormEvent, useEffect, useState } from "react";
import { CircleArrowUp, CircleStop } from "lucide-react";

type ComposerProps = {
  conversationId: string;
  queueCount: number;
  archived: boolean;
  runActive: boolean;
  cancelling: boolean;
  canStop: boolean;
  onSend: (content: string) => Promise<void>;
  onCancel: () => void;
};

export function Composer({ conversationId, queueCount, archived, runActive, cancelling, canStop, onSend, onCancel }: ComposerProps) {
  const [draft, setDraft] = useState("");

  useEffect(() => { setDraft(""); }, [conversationId]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const content = draft.trim();
    if (!content || archived) return;
    setDraft("");
    void onSend(content);
  }

  return <form className="composer" onSubmit={submit}>
    <div className="queue-status" role="status">Queue: {queueCount}{queueCount === 1 ? " message" : " messages"}</div>
    <div className="composer-input-wrap">
      <textarea value={draft} onChange={(event) => setDraft(event.target.value)} placeholder={archived ? "Restore this chat to continue" : runActive ? "Run active - type to queue a reply" : "Ask about this project..."} disabled={archived} rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
      {runActive
        ? (cancelling ? <span className="composer-btn cancelling">Stopping...</span> : <button type="button" className="composer-btn stop" onClick={onCancel} disabled={!canStop} title="Stop run" aria-label="Stop run"><CircleStop size={28} strokeWidth={1.5} /></button>)
        : <button type="submit" className="composer-btn send" disabled={!draft.trim() || archived} title="Send message" aria-label="Send message"><CircleArrowUp size={28} strokeWidth={1.5} /></button>}
    </div>
  </form>;
}
