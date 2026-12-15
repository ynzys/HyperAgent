import { useEffect, useLayoutEffect, useRef } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import "./TerminalTab.css";

type TerminalOutput = { session_id: string; data: number[] };
type TerminalCommandRequest = { id: string; command: string };
const MAX_COMMAND_OUTPUT_LENGTH = 32_000;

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
  onCommandCompleted,
  onCommandFailed,
}: {
  sessionId: string;
  directory: string;
  layoutRevision?: number;
  commandRequest?: TerminalCommandRequest;
  onCommandCompleted?: (requestId: string, output: string, exitCode: number | null, truncated: boolean) => void;
  onCommandFailed?: (requestId: string, error: string) => void;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const fitTerminalRef = useRef<(() => void) | null>(null);
  const commandRequestRef = useRef(commandRequest);
  const sendTerminalCommandRef = useRef<((request: TerminalCommandRequest) => void) | null>(null);
  const onCommandCompletedRef = useRef(onCommandCompleted);
  const onCommandFailedRef = useRef(onCommandFailed);
  const layoutRevisionRef = useRef(layoutRevision);
  commandRequestRef.current = commandRequest;
  onCommandCompletedRef.current = onCommandCompleted;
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
    let commandOutput = "";
    let commandOutputTruncated = false;
    let markerTail = "";
    let activeCommandId: string | null = null;
    let activeMarker = "";
    let completionPattern: RegExp | null = null;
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
      activeCommandId = request.id;
      const marker = `__HYPERAGENT_DONE_${request.id.replace(/[^a-zA-Z0-9]/g, "")}__=`;
      const isWindowsShell = navigator.userAgent.includes("Windows");
      const wrappedCommand = isWindowsShell
        ? `$global:LASTEXITCODE = $null\r${request.command}\r$haExit = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } elseif ($?) { 0 } else { 1 }; [Console]::WriteLine('${marker}' + $haExit)`
        : `${request.command}\rprintf '\\n${marker}%s\\n' "$?"\r`;
      commandOutput = "";
      commandOutputTruncated = false;
      markerTail = "";
      activeMarker = marker;
      completionPattern = new RegExp(`${marker}(-?\\d+)\\r?\\n`);
      void invoke("terminal_write", { sessionId, data: wrappedCommand })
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
          if (event.payload.session_id !== sessionId) return;
          const chunk = outputDecoder.decode(new Uint8Array(event.payload.data), { stream: true });
          if (!activeCommandId) {
            terminal.write(chunk);
            return;
          }
          const combined = markerTail + chunk;
          const completion = completionPattern?.exec(combined);
          if (completion) {
            const commandText = combined.slice(0, completion.index);
            const remainingText = combined.slice(completion.index + completion[0].length);
            terminal.write(commandText + remainingText);
            const available = MAX_COMMAND_OUTPUT_LENGTH - commandOutput.length;
            if (commandText.length > available) {
              commandOutput = commandText.slice(-MAX_COMMAND_OUTPUT_LENGTH);
              commandOutputTruncated = true;
            } else {
              commandOutput += commandText;
            }
            onCommandCompletedRef.current?.(
              activeCommandId,
              commandOutput,
              Number(completion[1]),
              commandOutputTruncated,
            );
            activeCommandId = null;
            activeMarker = "";
            completionPattern = null;
            markerTail = "";
            return;
          }
          const retainLength = activeMarker.length + 16;
          const safeLength = Math.max(0, combined.length - retainLength);
          const visibleText = combined.slice(0, safeLength);
          markerTail = combined.slice(safeLength);
          terminal.write(visibleText);
          const available = MAX_COMMAND_OUTPUT_LENGTH - commandOutput.length;
          if (visibleText.length > available) {
            commandOutput = visibleText.slice(-MAX_COMMAND_OUTPUT_LENGTH);
            commandOutputTruncated = true;
          } else {
            commandOutput += visibleText;
          }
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
