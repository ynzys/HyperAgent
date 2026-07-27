import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MessageView } from "../MessageView";

describe("MessageView", () => {
  it("renders a user message", () => {
    const message = {
      id: "1",
      role: "user" as const,
      content: "Hello, world",
      state: "complete",
      created_at: new Date().toISOString(),
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Hello, world")).toBeInTheDocument();
    expect(screen.getByText("YOU")).toBeInTheDocument();
  });

  it("renders an assistant message", () => {
    const message = {
      id: "2",
      role: "assistant" as const,
      content: "Hi there!",
      state: "complete",
      created_at: new Date().toISOString(),
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Hi there!")).toBeInTheDocument();
    expect(screen.getByText("HYPERAGENT")).toBeInTheDocument();
  });

  it("shows typing indicator when streaming with no content", () => {
    const message = {
      id: "3",
      role: "assistant" as const,
      content: "",
      state: "streaming",
      created_at: new Date().toISOString(),
    };
    render(<MessageView message={message} />);
    expect(screen.getByText("Thinking")).toBeInTheDocument();
  });

  it("applies correct CSS classes for roles", () => {
    const userMsg = { id: "4", role: "user" as const, content: "a", state: "complete", created_at: new Date().toISOString() };
    const assistantMsg = { id: "5", role: "assistant" as const, content: "b", state: "complete", created_at: new Date().toISOString() };

    const { container: userContainer } = render(<MessageView message={userMsg} />);
    expect(userContainer.querySelector(".message.user")).toBeInTheDocument();

    const { container: assistantContainer } = render(<MessageView message={assistantMsg} />);
    expect(assistantContainer.querySelector(".message.assistant")).toBeInTheDocument();
  });
});
