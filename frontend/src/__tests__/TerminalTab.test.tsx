import { act, cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const terminalMocks = vi.hoisted(() => ({
  invoke: vi.fn().mockResolvedValue(undefined),
  listen: vi.fn().mockResolvedValue(() => undefined),
  fit: vi.fn(),
  proposeDimensions: vi.fn(() => ({ cols: 80, rows: 40 })),
  terminal: {
    cols: 80,
    rows: 24,
    options: {},
    loadAddon: vi.fn(),
    open: vi.fn(),
    resize: vi.fn((cols: number, rows: number) => {
      terminalMocks.terminal.cols = cols;
      terminalMocks.terminal.rows = rows;
    }),
    onData: vi.fn(() => ({ dispose: vi.fn() })),
    onResize: vi.fn(() => ({ dispose: vi.fn() })),
    write: vi.fn(),
    focus: vi.fn(),
    dispose: vi.fn(),
  },
}));

const originalWindowWidthDescriptor = Object.getOwnPropertyDescriptor(window, "innerWidth");

vi.mock("@tauri-apps/api/core", () => ({ invoke: terminalMocks.invoke }));
vi.mock("@tauri-apps/api/event", () => ({ listen: terminalMocks.listen }));
vi.mock("@xterm/xterm", () => ({ Terminal: class { constructor(options: { cols: number }) { terminalMocks.terminal.cols = options.cols; return terminalMocks.terminal; } } }));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit = terminalMocks.fit; proposeDimensions = terminalMocks.proposeDimensions; } }));

import { TerminalTab } from "../preview/TerminalTab";

describe("TerminalTab", () => {
  beforeEach(() => {
    terminalMocks.invoke.mockClear().mockResolvedValue(undefined);
    terminalMocks.listen.mockClear().mockResolvedValue(() => undefined);
    terminalMocks.fit.mockReset().mockImplementation(() => {
      if (document.querySelector(".shell")?.classList.contains("preview-maximized")) {
        terminalMocks.terminal.cols = 200;
        terminalMocks.terminal.rows = 40;
      }
    });
    terminalMocks.proposeDimensions.mockReset().mockReturnValue({ cols: 80, rows: 40 });
    terminalMocks.terminal.resize.mockClear();
    terminalMocks.terminal.cols = 80;
    terminalMocks.terminal.rows = 24;
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    if (originalWindowWidthDescriptor) Object.defineProperty(window, "innerWidth", originalWindowWidthDescriptor);
  });

  it("starts wide while the preview is narrow and fits again when maximized", async () => {
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 1600 });
    const { container, rerender } = render(<div className="shell"><TerminalTab sessionId="terminal-1" directory="C:/project" layoutRevision={0} /></div>);
    const host = container.querySelector(".preview-terminal") as HTMLDivElement;
    Object.defineProperties(host, {
      clientWidth: { configurable: true, value: 1200 },
      clientHeight: { configurable: true, value: 800 },
    });

    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_start", expect.objectContaining({ cols: expect.any(Number), rows: 40 })));
    const startArgs = terminalMocks.invoke.mock.calls.find(([command]) => command === "terminal_start")?.[1] as { cols: number; rows: number };
    expect(startArgs.cols).toBeGreaterThan(120);
    expect(startArgs.rows).toBe(40);
    terminalMocks.invoke.mockClear();
    rerender(<div className="shell preview-maximized"><TerminalTab sessionId="terminal-1" directory="C:/project" layoutRevision={1} /></div>);

    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_resize", {
      sessionId: "terminal-1",
      cols: 200,
      rows: 40,
    }));
  });

  it("writes a requested command into the PTY after the session starts", async () => {
    const onCommandCompleted = vi.fn();
    let outputListener: ((event: { payload: { session_id: string; data: number[] } }) => void) | undefined;
    terminalMocks.listen.mockImplementation(async (_event, listener) => {
      outputListener = listener as typeof outputListener;
      return () => undefined;
    });
    render(
      <div className="shell">
        <TerminalTab
          sessionId="terminal-2"
          directory="C:/project"
          commandRequest={{ id: "run-1", command: "Get-ChildItem" }}
          onCommandCompleted={onCommandCompleted}
        />
      </div>,
    );

    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_write", {
      sessionId: "terminal-2",
      data: expect.stringContaining("Get-ChildItem\rprintf"),
    }));
    expect(onCommandCompleted).not.toHaveBeenCalled();
    await act(async () => {
      outputListener?.({
        payload: {
          session_id: "terminal-2",
          data: Array.from(new TextEncoder().encode("hello\r\n__HYPERAGENT_DONE_ru")),
        },
      });
      outputListener?.({
        payload: {
          session_id: "terminal-2",
          data: Array.from(new TextEncoder().encode("n1__=0\r\n")),
        },
      });
    });
    expect(onCommandCompleted).toHaveBeenCalledWith("run-1", "hello\r\n", 0, false);
  });

  it("sends only the requested command on Windows and hides prompt markers", async () => {
    vi.stubGlobal("navigator", { userAgent: "Windows" });
    const onCommandCompleted = vi.fn();
    let outputListener: ((event: { payload: { session_id: string; data: number[] } }) => void) | undefined;
    terminalMocks.listen.mockImplementation(async (_event, listener) => {
      outputListener = listener as typeof outputListener;
      return () => undefined;
    });
    render(
      <div className="shell">
        <TerminalTab
          sessionId="terminal-windows"
          directory="C:/project"
          commandRequest={{ id: "run-windows", command: "Get-ChildItem" }}
          onCommandCompleted={onCommandCompleted}
        />
      </div>,
    );

    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_start", expect.any(Object)));
    await act(async () => {
      outputListener?.({
        payload: {
          session_id: "terminal-windows",
          data: Array.from(new TextEncoder().encode("__HYPERAGENT_PROMPT__:0\r\nPS G:\\AITest> ")),
        },
      });
    });
    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_write", {
      sessionId: "terminal-windows",
      data: "Get-ChildItem\r",
    }));
    await act(async () => {
      outputListener?.({
        payload: {
          session_id: "terminal-windows",
          data: Array.from(new TextEncoder().encode("PS G:\\AITest> Get-ChildItem\r\nlisting\r\n__HYPERAGENT_PROMPT__:0\r\nPS G:\\AITest> ")),
        },
      });
    });
    expect(onCommandCompleted).toHaveBeenCalledWith("run-windows", expect.stringContaining("listing"), 0, false);
    expect(terminalMocks.terminal.write.mock.calls.flat().join("")).not.toContain("__HYPERAGENT_PROMPT__");
  });

  it("uses the PowerShell prompt as a fallback when the completion hook is unavailable", async () => {
    vi.stubGlobal("navigator", { userAgent: "Windows" });
    const onCommandCompleted = vi.fn();
    let outputListener: ((event: { payload: { session_id: string; data: number[] } }) => void) | undefined;
    terminalMocks.listen.mockImplementation(async (_event, listener) => {
      outputListener = listener as typeof outputListener;
      return () => undefined;
    });
    render(
      <div className="shell">
        <TerminalTab
          sessionId="terminal-fallback"
          directory="C:/project"
          commandRequest={{ id: "run-fallback", command: "Get-ChildItem" }}
          onCommandCompleted={onCommandCompleted}
        />
      </div>,
    );

    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_start", expect.any(Object)));
    await act(async () => {
      outputListener?.({
        payload: {
          session_id: "terminal-fallback",
          data: Array.from(new TextEncoder().encode("PS G:\\AITest> ")),
        },
      });
    });
    await waitFor(() => expect(terminalMocks.invoke).toHaveBeenCalledWith("terminal_write", {
      sessionId: "terminal-fallback",
      data: "Get-ChildItem\r",
    }));
    await act(async () => {
      outputListener?.({
        payload: {
          session_id: "terminal-fallback",
          data: Array.from(new TextEncoder().encode("PS G:\\AITest> Get-ChildItem\r\nlisting\r\nPS G:\\AITest> ")),
        },
      });
    });
    expect(onCommandCompleted).toHaveBeenCalledWith("run-fallback", expect.stringContaining("listing"), null, false);
  });
});
