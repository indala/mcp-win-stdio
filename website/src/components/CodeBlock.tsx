"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";

interface CodeBlockProps {
  code: string;
  label?: string;
  language?: string;
  compact?: boolean;
}

export function CodeBlock({
  code,
  label,
  language = "powershell",
  compact = false,
}: CodeBlockProps) {
  const [copied, setCopied] = useState(false);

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
    <div className="group relative overflow-hidden rounded-xl border border-slate-700/60 bg-[#050811]">
      {label && (
        <div className="flex items-center justify-between border-b border-slate-800/80 bg-slate-900/60 px-4 py-2">
          <span className="font-mono text-xs text-slate-400">{label}</span>
          <span className="font-mono text-[11px] uppercase tracking-wider text-slate-500">
            {language}
          </span>
        </div>
      )}
      <div className={`relative flex items-start justify-between ${compact ? "px-4 py-3" : "p-4"}`}>
        <pre className="overflow-x-auto pr-10 font-mono text-sm leading-relaxed text-slate-200">
          <code>{code}</code>
        </pre>
        <button
          type="button"
          onClick={handleCopy}
          aria-label="Copy code"
          className="absolute right-3 top-3 inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700/70 bg-slate-900/80 text-slate-400 transition hover:border-sky-400/60 hover:text-sky-300"
        >
          {copied ? <Check className="h-4 w-4 text-emerald-400" /> : <Copy className="h-4 w-4" />}
        </button>
      </div>
    </div>
  );
}
