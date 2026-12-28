"use client";

import { useMemo, useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";

interface CodeBlockProps {
  code: string;
  label?: string;
  language?: string;
  compact?: boolean;
}

function highlightJsonLine(line: string, lineIdx: number): ReactNode {
  const tokens: ReactNode[] = [];
  const regex =
    /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let part = 0;

  while ((match = regex.exec(line)) !== null) {
    if (match.index > last) {
      tokens.push(line.slice(last, match.index));
    }
    const [full, strToken, colon, boolToken, numToken] = match;
    if (strToken) {
      if (colon) {
        tokens.push(
          <span key={`${lineIdx}-${part++}`} className="text-accent-text">
            {strToken}
          </span>
        );
        tokens.push(colon);
      } else {
        tokens.push(
          <span key={`${lineIdx}-${part++}`} className="text-success">
            {strToken}
          </span>
        );
      }
    } else if (boolToken || numToken) {
      tokens.push(
        <span key={`${lineIdx}-${part++}`} className="text-warning">
          {full}
        </span>
      );
    }
    last = match.index + full.length;
  }
  if (last < line.length) {
    tokens.push(line.slice(last));
  }
  return tokens;
}

function highlightShellLine(line: string, lineIdx: number): ReactNode {
  const trimmed = line.trimStart();
  if (trimmed.startsWith("#")) {
    return <span className="text-muted-foreground">{line}</span>;
  }
  const tokens: ReactNode[] = [];
  const regex =
    /("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(--?[a-zA-Z0-9][a-zA-Z0-9_-]*)|(\b(?:mws|mcp-win-stdio|pip|uv|python|git|gh|ngrok|cloudflared)\b)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let part = 0;

  while ((match = regex.exec(line)) !== null) {
    if (match.index > last) {
      tokens.push(line.slice(last, match.index));
    }
    const [full, strToken, flagToken, cmdToken] = match;
    if (strToken) {
      tokens.push(
        <span key={`${lineIdx}-${part++}`} className="text-success">
          {strToken}
        </span>
      );
    } else if (flagToken) {
      tokens.push(
        <span key={`${lineIdx}-${part++}`} className="text-warning">
          {flagToken}
        </span>
      );
    } else if (cmdToken) {
      tokens.push(
        <span key={`${lineIdx}-${part++}`} className="font-semibold text-accent-text">
          {cmdToken}
        </span>
      );
    }
    last = match.index + full.length;
  }
  if (last < line.length) {
    tokens.push(line.slice(last));
  }
  return tokens;
}

function renderHighlighted(code: string, language: string): ReactNode {
  const lang = language.toLowerCase();
  const lines = code.split("\n");
  if (lang === "json") {
    return lines.map((line, i) => (
      <span key={i}>
        {highlightJsonLine(line, i)}
        {i < lines.length - 1 ? "\n" : null}
      </span>
    ));
  }
  if (lang === "powershell" || lang === "bash" || lang === "sh" || lang === "cmd") {
    return lines.map((line, i) => (
      <span key={i}>
        {highlightShellLine(line, i)}
        {i < lines.length - 1 ? "\n" : null}
      </span>
    ));
  }
  if (lang === "text") {
    return lines.map((line, i) => {
      const hashIdx = line.indexOf("#");
      const content =
        hashIdx !== -1 ? (
          <>
            {line.slice(0, hashIdx)}
            <span className="text-muted-foreground">{line.slice(hashIdx)}</span>
          </>
        ) : (
          line
        );
      return (
        <span key={i}>
          {content}
          {i < lines.length - 1 ? "\n" : null}
        </span>
      );
    });
  }
  return code;
}

export function CodeBlock({
  code,
  label,
  language = "powershell",
  compact = false,
}: CodeBlockProps) {
  const [copied, setCopied] = useState(false);
  const highlighted = useMemo(() => renderHighlighted(code, language), [code, language]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API may be unavailable in non-HTTPS contexts
    }
  };

  return (
    <div className="terminal-dark group relative overflow-hidden rounded-xl border border-border bg-muted">
      {label && (
        <div className="terminal-bar flex items-center justify-between border-b border-border bg-muted/80 px-4 py-2">
          <span className="font-mono text-xs text-foreground">{label}</span>
          <span className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
            {language}
          </span>
        </div>
      )}
      <div className={`relative flex items-start justify-between ${compact ? "px-4 py-3" : "p-4"}`}>
        <pre className="w-full overflow-x-auto pr-10 font-mono text-sm leading-relaxed text-foreground">
          <code>{highlighted}</code>
        </pre>
        <button
          type="button"
          onClick={handleCopy}
          aria-label="Copy code"
          className="terminal-btn absolute right-3 top-3 inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-muted/80 text-muted-foreground transition hover:border-accent-text/60 hover:text-accent-text"
        >
          {copied ? <Check className="h-4 w-4 text-success" /> : <Copy className="h-4 w-4" />}
        </button>
      </div>
    </div>
  );
}
