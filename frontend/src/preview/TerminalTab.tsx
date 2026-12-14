import { useEffect, useLayoutEffect, useRef } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import "./TerminalTab.css";

type TerminalOutput = { session_id: string; data: number[] };
type TerminalCommandRequest = { id: string; command: string };

function initialTerminalColumns(host: HTMLElement, fontFamily: string, fontSize: number) {
  const shell = host.closest<HTMLElement>(".shell");
  const styles = shell ? getComputedStyle(shell) : getComputedStyle(document.documentElement);
  const sidebarWidth = Number.parseFloat(styles.getPropertyValue("--sidebar-width")) || 0;
  const availableWidth = Math.max(640, window.innerWidth - sidebarWidth - 32);
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  let cellWidth = fontSize * 0.6;
  if (context) {
    context.font = `${fontSize}px ${fontFamily}`;
    cellWidth = context.measureText("M").width;
  }
  return Math.max(80, Math.floor(availableWidth / Math.max(cellWidth, 1)));
}

export function TerminalTab({
  sessionId,
  directory,
  layoutRevision = 0,
  commandRequest,
  onCommandSubmitted,
  onCommandFailed,
}: {
  sessionId: string;
  directory: string;
  layoutRevision?: number;
  commandRequest?: TerminalCommandRequest;
  onCommandSubmitted?: (requestId: string) => void;
  onCommandFailed?: (requestId: string, error: string) => void;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const fitTerminalRef = useRef<(() => void) | null>(null);
  const commandRequestRef = useRef(commandRequest);
  const sendTerminalCommandRef = useRef<((request: TerminalCommandRequest) => void) | null>(null);
  const onCommandSubmittedRef = useRef(onCommandSubmitted);
  const onCommandFailedRef = useRef(onCommandFailed);
  const layoutRevisionRef = useRef(layoutRevision);
  commandRequestRef.current = commandRequest;
  onCommandSubmittedRef.current = onCommandSubmitted;
  onCommandFailedRef.current = onCommandFailed;
  layoutRevisionRef.current = layoutRevision;

  useEffect(() => {
    if (commandRequest) sendTerminalCommandRef.current?.(commandRequest);
  }, [commandRequest?.id]);

  useLayoutEffect(() => {
    let secondFrame = 0;
    const firstFrame = requestAnimationFrame(() => {
      secondFrame = requestAnimationFrame(() => fitTerminalRef.current?.());
    });
    return () => {
      cancelAnimationFrame(firstFrame);
      if (secondFrame) cancelAnimationFrame(secondFrame);
    };
  }, [layoutRevision]);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    const fontFamily = getComputedStyle(host).getPropertyValue("--font-mono").trim() || "Consolas, monospace";
    const fontSize = 13;
    const terminal = new Terminal({
      convertEol: true,
      cursorBlink: true,
      fontFamily,
      fontSize,
      cols: initialTerminalColumns(host, fontFamily, fontSize),
    });
    const updateTheme = () => {
      const styles = getComputedStyle(host);
      terminal.options.theme = {
        background: styles.getPropertyValue("--surface").trim() || "#fff",
        foreground: styles.getPropertyValue("--text-strong").trim() || "#20242a",
        cursor: styles.getPropertyValue("--accent").trim() || "#3574d4",
        selectionBackground: styles.getPropertyValue("--accent-muted").trim() || "#b7d1fa",
      };
    };
    updateTheme();
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(host);

    let disposed = false;
    let sessionStarted = false;
    const sentCommandIds = new Set<string>();
    let unlisten: (() => void) | undefined;
    let layoutFrame = 0;
    let resizeRequest: Promise<unknown> = Promise.resolve();
    const outputDecoder = new TextDecoder();
    const resizePty = (cols: number, rows: number) => {
      if (!sessionStarted || disposed) return;
      resizeRequest = resizeRequest
        .catch(() => undefined)
        .then(() => invoke("terminal_resize", { sessionId, cols, rows }))
        .catch((error) => terminal.write(`\r\nTerminal resize failed: ${String(error)}\r\n`));
    };
    const resizeSubscription = terminal.onResize(({ cols, rows }) => resizePty(cols, rows));
    const sendTerminalCommand = (request: TerminalCommandRequest) => {
      if (!sessionStarted || disposed || sentCommandIds.has(request.id)) return;
      sentCommandIds.add(request.id);
      void invoke("terminal_write", { sessionId, data: `${request.command}\r` })
        .then(() => onCommandSubmittedRef.current?.(request.id))
        .catch((error) => {
          sentCommandIds.delete(request.id);
          const message = String(error);
          terminal.write(`\r\nTerminal command failed: ${message}\r\n`);
          onCommandFailedRef.current?.(request.id, message);
        });
    };
    sendTerminalCommandRef.current = sendTerminalCommand;
    const fitTerminal = () => {
      if (disposed || !host.clientWidth || !host.clientHeight) return;
      const dimensions = fit.proposeDimensions();
      if (layoutRevisionRef.current > 0) {
        fit.fit();
      } else if (dimensions && terminal.rows !== dimensions.rows) {
        terminal.resize(terminal.cols, dimensions.rows);
      }
      resizePty(terminal.cols, terminal.rows);
    };
    fitTerminalRef.current = fitTerminal;
    const scheduleFit = () => {
      if (layoutFrame) cancelAnimationFrame(layoutFrame);
      layoutFrame = requestAnimationFrame(() => {
        layoutFrame = requestAnimationFrame(() => {
          layoutFrame = 0;
          fitTerminal();
        });
      });
    };
    const resizeObserver = new ResizeObserver(scheduleFit);
    resizeObserver.observe(host);
    if (host.parentElement) resizeObserver.observe(host.parentElement);
    const themeRoot = host.closest<HTMLElement>(".shell") || document.documentElement;
    const themeObserver = new MutationObserver(updateTheme);
    themeObserver.observe(themeRoot, { attributes: true, attributeFilter: ["data-theme", "data-accent"] });
    const layoutObserver = new MutationObserver(scheduleFit);
    layoutObserver.observe(themeRoot, { attributes: true, attributeFilter: ["class"] });
    window.addEventListener("resize", scheduleFit);
    const dataSubscription = terminal.onData((data) => {
      if (sessionStarted) void invoke("terminal_write", { sessionId, data }).catch(() => undefined);
    });

    void (async () => {
      try {
        unlisten = await listen<TerminalOutput>("terminal-output", (event) => {
          if (event.payload.session_id === sessionId) terminal.write(outputDecoder.decode(new Uint8Array(event.payload.data), { stream: true }));
        });
        if (disposed) {
          unlisten();
          return;
        }
        fitTerminal();
        await invoke("terminal_start", {
          sessionId,
          directory,
          cols: Math.max(terminal.cols, 80),
          rows: Math.max(terminal.rows, 24),
        });
        if (disposed) {
          await invoke("terminal_stop", { sessionId });
          return;
        }
        sessionStarted = true;
        fitTerminal();
        terminal.focus();
        if (commandRequestRef.current) sendTerminalCommand(commandRequestRef.current);
      } catch (error) {
        terminal.write(`\r\n${String(error)}\r\n`);
      }
    })();

    return () => {
      disposed = true;
      fitTerminalRef.current = null;
      sendTerminalCommandRef.current = null;
      resizeObserver.disconnect();
      themeObserver.disconnect();
      layoutObserver.disconnect();
      window.removeEventListener("resize", scheduleFit);
      if (layoutFrame) cancelAnimationFrame(layoutFrame);
      dataSubscription.dispose();
      resizeSubscription.dispose();
      unlisten?.();
      terminal.dispose();
      void invoke("terminal_stop", { sessionId }).catch(() => undefined);
    };
  }, [directory, sessionId]);

  return <div className="preview-terminal" ref={hostRef} />;
}
