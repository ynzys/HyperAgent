import { Message } from "./api";
import "./MessageView.css";

function visibleAssistantContent(content: string) {
  const candidate = content.trimStart();
  if (!candidate.startsWith('{"steps"')) return content;
  try {
    const parsed: unknown = JSON.parse(candidate);
    if (!parsed || typeof parsed !== "object" || !Array.isArray((parsed as { steps?: unknown }).steps)) return content;
    const output = (parsed as { steps: unknown[] }).steps.find((step): step is { kind: "output"; value: string } => (
      Boolean(step) && typeof step === "object" && (step as { kind?: unknown }).kind === "output" && typeof (step as { value?: unknown }).value === "string"
    ));
    return output?.value || "";
  } catch {
    // Streaming structured envelopes are incomplete until the final chunk arrives.
    return "";
  }
}

export function MessageView({ message }: { message: Message }) {
  if (message.role === "system") {
    return <article className="message system" role="status"><div className="message-content">{message.content}</div></article>;
  }

  const content = message.role === "assistant" ? visibleAssistantContent(message.content) : message.content;
  return (
    <article className={`message ${message.role}`}>
      <div className="message-role">{message.role === "assistant" ? "HYPERAGENT" : "YOU"}</div>
      <div className="message-content">
        {content || (message.state === "streaming" ? <span className="typing">Thinking</span> : null)}
      </div>
    </article>
  );
}
