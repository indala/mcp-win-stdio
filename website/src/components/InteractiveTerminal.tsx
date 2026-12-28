"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy, RotateCcw, Terminal } from "lucide-react";
import {
  applyTerminalInput,
  createTerminalSession,
  getVisibleOptions,
  resetTerminalSession,
  type TerminalFlowDef,
} from "@/lib/terminal-engine";

interface InteractiveTerminalProps<S> {
  flow: TerminalFlowDef<S>;
  /** Optional subtitle shown under the terminal header bar. */
  caption?: string;
  /** Optional extra control slot rendered in the toolbar above the terminal. */
  toolbarExtra?: (session: ReturnType<typeof createTerminalSession<S>>, setState: (updater: (prev: S) => S) => void) => React.ReactNode;
}

export function InteractiveTerminal<S>({
  flow,
  caption,
  toolbarExtra,
}: InteractiveTerminalProps<S>) {
  const [session, setSession] = useState(() => createTerminalSession(flow));
  const [inputValue, setInputValue] = useState("");
  const [copied, setCopied] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const logEndRef = useRef<HTMLDivElement>(null);

  const visibleOptions = useMemo(
    () => getVisibleOptions(flow, session.state),
    [flow, session.state]
  );

  const headerLines = useMemo(
    () => flow.renderHeader(session.state),
    [flow, session.state]
  );

  const agentCommand = useMemo(
    () => flow.toAgentCommand(session.state),
    [flow, session.state]
  );

  useEffect(() => {
    if (session.history.length > 0) {
      logEndRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [session.history.length]);

  const submitInput = useCallback(
    (raw: string) => {
      setSession((prev) => applyTerminalInput(flow, prev, raw));
      setInputValue("");
      requestAnimationFrame(() => {
        inputRef.current?.focus();
      });
    },
    [flow]
  );

  const handleReset = useCallback(() => {
    setSession(resetTerminalSession(flow));
    setInputValue("");
    requestAnimationFrame(() => {
      inputRef.current?.focus();
    });
  }, [flow]);

  const handleCopyAgentCmd = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(agentCommand);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be unavailable in non-HTTPS/restricted contexts.
    }
  }, [agentCommand]);

  const updateState = useCallback((updater: (prev: S) => S) => {
    setSession((prev) => ({
      ...prev,
      state: updater(prev.state),
    }));
  }, []);

  return (
    <div className="space-y-3">
      {(caption || toolbarExtra) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {caption ? (
            <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              {caption}
            </p>
          ) : (
            <span />
          )}
          {toolbarExtra && toolbarExtra(session, updateState)}
        </div>
      )}

      <div
        className="terminal-dark overflow-hidden rounded-xl border shadow-sm"
        style={{
          backgroundColor: "var(--surface-terminal)",
          borderColor: "var(--border-strong)",
          color: "var(--text)",
        }}
      >
        {/* Terminal chrome bar */}
        <div
          className="terminal-bar flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2 sm:px-4"
          style={{
            backgroundColor: "var(--surface-terminal-bar)",
            borderColor: "var(--border)",
          }}
        >
          <div
            className="flex items-center gap-2 font-mono text-xs"
            style={{ color: "var(--text-secondary)" }}
          >
            <Terminal
              className="h-3.5 w-3.5 shrink-0"
              style={{ color: "var(--accent-text)" }}
              aria-hidden="true"
            />
            <span>{flow.command}</span>
            <span
              className="rounded border px-1.5 py-0.5 text-[10px]"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
                color: "var(--text-secondary)",
              }}
            >
              interactive simulator
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleReset}
              className="terminal-btn inline-flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-[11px] transition hover:opacity-90"
              style={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border-strong)",
                color: "var(--text)",
              }}
              aria-label="Reset terminal simulator"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              <span>Reset</span>
            </button>
          </div>
        </div>

        {/* Terminal body — no min-w-[600px], wraps cleanly on 390px mobile */}
        <div
          className="max-h-[540px] overflow-y-auto p-3 font-mono text-[11px] leading-relaxed sm:p-4 sm:text-xs"
          style={{ color: "var(--text)" }}
        >
          <div style={{ color: "var(--text-muted)" }}>
            C:\Users\&lt;your-profile&gt;&gt;{flow.command}
          </div>

          {/* Menu banner */}
          <div
            className="mt-2 whitespace-pre-wrap break-words border-y py-1.5 text-center font-semibold"
            style={{
              borderColor: "var(--border-strong)",
              color: "var(--accent-text)",
            }}
          >
            {flow.title}
          </div>

          {/* Live state header */}
          <div className="mt-2 space-y-0.5">
            {headerLines.map((line, i) => (
              <div
                key={i}
                className="whitespace-pre-wrap break-words"
                style={{ color: "var(--text)" }}
              >
                {line}
              </div>
            ))}
          </div>

          {/* Clickable menu options */}
          {!session.exited && !session.activePrompt && (
            <div
              className="mt-3 border-t pt-2"
              style={{ borderColor: "var(--border-strong)" }}
            >
              <div className="space-y-1">
                {visibleOptions.map((opt) => {
                  const note = opt.note?.(session.state);
                  return (
                    <button
                      key={opt.key}
                      type="button"
                      onClick={() => submitInput(opt.key)}
                      className="group flex w-full flex-wrap items-baseline gap-x-2 rounded px-1.5 py-1 text-left transition hover:bg-[var(--accent-soft)] focus-visible:outline-2 focus-visible:outline-[var(--focus-ring)]"
                    >
                      <span
                        className="shrink-0 font-semibold"
                        style={{ color: "var(--amber-text)" }}
                      >
                        [{opt.key}]
                      </span>
                      <span
                        className="min-w-0 flex-1 break-words"
                        style={{ color: "var(--text)" }}
                      >
                        {opt.label(session.state)}
                      </span>
                      {note && (
                        <span
                          className="text-[10px]"
                          style={{ color: "var(--text-muted)" }}
                        >
                          {note}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Output / guard history log */}
          {session.history.length > 0 && (
            <div
              className="mt-3 space-y-1 border-t pt-2"
              style={{ borderColor: "var(--border-strong)" }}
              aria-live="polite"
            >
              {session.history.map((entry) => {
                const entryColor =
                  entry.kind === "input"
                    ? "var(--emerald-text)"
                    : entry.kind === "error"
                      ? "var(--rose-text)"
                      : entry.kind === "warning"
                        ? "var(--amber-text)"
                        : entry.kind === "info"
                          ? "var(--accent-text)"
                          : "var(--text)";
                return (
                  <div
                    key={entry.id}
                    className="whitespace-pre-wrap break-words"
                    style={{ color: entryColor }}
                  >
                    {entry.kind === "input" ? `> ${entry.text}` : entry.text}
                  </div>
                );
              })}
              <div ref={logEndRef} />
            </div>
          )}

          {/* Active prompt input */}
          {!session.exited ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                submitInput(inputValue);
              }}
              className="mt-3 flex flex-wrap items-center gap-2 border-t pt-2.5"
              style={{ borderColor: "var(--border-strong)" }}
            >
              <label
                htmlFor={`${flow.id}-prompt-input`}
                className="shrink-0"
                style={{ color: "var(--accent-text)" }}
              >
                {session.activePrompt ? session.activePrompt.prompt : flow.promptText}
              </label>
              <input
                ref={inputRef}
                id={`${flow.id}-prompt-input`}
                type="text"
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                placeholder={
                  session.activePrompt?.placeholder ?? "Type key & press Enter"
                }
                autoComplete="off"
                spellCheck={false}
                className="min-w-[120px] flex-1 rounded border px-2 py-1 font-mono text-xs placeholder:opacity-60 focus:outline-none focus:ring-1 focus:ring-[var(--focus-ring)]"
                style={{
                  backgroundColor: "var(--surface)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text)",
                }}
              />
              <button
                type="submit"
                className="terminal-btn rounded border px-2.5 py-1 font-mono text-[11px] font-medium transition hover:opacity-90"
                style={{
                  backgroundColor: "var(--surface)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text)",
                }}
              >
                Enter
              </button>
            </form>
          ) : (
            <div
              className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t pt-2.5"
              style={{
                borderColor: "var(--border-strong)",
                color: "var(--text-muted)",
              }}
            >
              <span>Session ended.</span>
              <button
                type="button"
                onClick={handleReset}
                className="terminal-btn inline-flex items-center gap-1 rounded border px-2.5 py-1 font-mono text-[11px] transition hover:opacity-90"
                style={{
                  backgroundColor: "var(--surface)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text)",
                }}
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                Restart simulator
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Live annotation */}
      {session.lastAnnotation && (
        <p
          className="rounded-lg border px-3 py-2 text-xs leading-relaxed"
          style={{
            borderColor: "var(--accent-border)",
            backgroundColor: "var(--accent-soft)",
            color: "var(--text)",
          }}
        >
          {session.lastAnnotation}
        </p>
      )}

      {/* Equivalent non-interactive Agent command */}
      <div
        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2.5"
        style={{
          borderColor: "var(--border)",
          backgroundColor: "var(--surface-subtle)",
        }}
      >
        <div className="min-w-0 flex-1">
          <div
            className="text-[10px] font-semibold uppercase tracking-wider"
            style={{ color: "var(--text-muted)" }}
          >
            Equivalent Agent View command
          </div>
          <code
            className="mt-0.5 block break-all font-mono text-[11px] sm:text-xs"
            style={{ color: "var(--accent-text)" }}
          >
            {agentCommand}
          </code>
        </div>
        <button
          type="button"
          onClick={handleCopyAgentCmd}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition hover:bg-[var(--surface)]"
          style={{
            borderColor: "var(--border)",
            color: "var(--text)",
          }}
          aria-label="Copy equivalent agent command"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
    </div>
  );
}
