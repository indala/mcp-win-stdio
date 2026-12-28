"use client";

import { useMemo } from "react";
import { createTunnelFlow } from "@/lib/terminal-flows";
import type { CliConditionalNote } from "@/data/cli";
import { InteractiveTerminal } from "@/components/InteractiveTerminal";
import { ConditionalNote } from "@/components/ConditionalNote";
import { CodeBlock } from "@/components/CodeBlock";

interface TunnelCommandDocsProps {
  conditionalNotes?: CliConditionalNote[];
}

export function TunnelCommandDocs({ conditionalNotes = [] }: TunnelCommandDocsProps) {
  const flow = useMemo(() => createTunnelFlow(), []);

  return (
    <div className="space-y-6">
      <InteractiveTerminal
        flow={flow}
        caption="Click any menu option or type a key and press Enter to mirror the real mws tunnel pre-flight flow."
        toolbarExtra={(session, setState) => (
          <label
            className="inline-flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1 text-[11px] font-medium"
            style={{
              borderColor: "var(--border)",
              backgroundColor: "var(--surface-subtle)",
              color: "var(--text-secondary)",
            }}
          >
            <input
              type="checkbox"
              checked={session.state.stateless_http}
              onChange={(e) =>
                setState((prev) => ({
                  ...prev,
                  stateless_http: e.target.checked,
                }))
              }
              className="h-3.5 w-3.5 accent-[var(--accent-brand)]"
            />
            <span className="font-mono">--stateless-http</span>
          </label>
        )}
      />

      {conditionalNotes.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-1 md:grid-cols-3">
          {conditionalNotes.map((note) => (
            <ConditionalNote
              key={note.condition}
              condition={note.condition}
              detail={note.detail}
            />
          ))}
        </div>
      )}

      <div
        className="space-y-3 rounded-xl border p-4"
        style={{
          borderColor: "var(--border)",
          backgroundColor: "var(--surface-subtle)",
        }}
      >
        <h3 className="text-sm font-semibold" style={{ color: "var(--text)" }}>
          Troubleshooting
        </h3>
        <div className="grid gap-3 md:grid-cols-2">
          <CodeBlock
            label="ngrok CLI missing from PATH"
            language="powershell"
            code={`❌ Error: 'ngrok' CLI is not installed or not found in system PATH.
   'mws tunnel --type ngrok' requires ngrok to expose your local tools.`}
            compact
          />

          <CodeBlock
            label="cloudflared CLI missing from PATH"
            language="powershell"
            code={`❌ Error: 'cloudflared' CLI is not installed or not found in system PATH.
   'mws tunnel' requires Cloudflare Tunnel to expose your local tools to ChatGPT & Gemini.
   (Tip: or use '--provider ngrok' or '--provider direct')`}
            compact
          />

          <CodeBlock
            label="--mode read_write with --auth none"
            language="powershell"
            code={`# Non-interactive startup forces read_only and prints advisory:
⚠️  SECURITY ADVISORY: UNAUTHENTICATED PUBLIC TUNNEL (--auth none)
• Security Mode:    READ_ONLY (Forced by unauthenticated mode)

# Interactive menu option [3] rejects toggling to read_write:
⚠️  Security mode cannot be changed to 'read_write' in unauthenticated mode.`}
            compact
          />

          <CodeBlock
            label="Typo / invalid subcommand (exit code 2)"
            language="powershell"
            code={`C:\\Users\\<your-profile>>mws tunnle --help
usage: mcp-win-stdio [-h] [--version] <command> ...
mcp-win-stdio: error: argument <command>: invalid choice: 'tunnle' (choose from 'server', 'guide', 'run', 'config', 'cfg', 'configure', 'doctor', 'list', 'status', 'update', 'upgrade', 'install', 'uninstall', 'workflow', 'wf', 'hub', 'tunnel', 'mcp', 'foreign')`}
            compact
          />
        </div>
      </div>
    </div>
  );
}
