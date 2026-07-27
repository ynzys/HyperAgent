import { Message } from "./api";
import "./MessageView.css";

export function MessageView({ message }: { message: Message }) {
  return (
    <article className={`message ${message.role}`}>
      <div className="message-role">{message.role === "assistant" ? "HYPERAGENT" : "YOU"}</div>
      <div className="message-content">
        {message.content || (message.state === "streaming" ? <span className="typing">Thinking</span> : null)}
      </div>
    </article>
  );
}
