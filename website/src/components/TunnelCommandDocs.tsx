"use client";

import { useMemo } from "react";
import { createTunnelFlow } from "@/lib/terminal-flows";
import type { CliConditionalNote } from "@/data/cli";
import { DualViewBlock } from "@/components/DualViewBlock";
import { InteractiveTerminal } from "@/components/InteractiveTerminal";
import { ConditionalNote } from "@/components/ConditionalNote";
import { PerspectiveToggle } from "@/components/PerspectiveToggle";
import { CodeBlock } from "@/components/CodeBlock";

interface TunnelCommandDocsProps {
  conditionalNotes?: CliConditionalNote[];
}

export function TunnelCommandDocs({ conditionalNotes = [] }: TunnelCommandDocsProps) {
  const flow = useMemo(() => createTunnelFlow(), []);

  const userContent = (
    <div className="space-y-4">
      <InteractiveTerminal
        flow={flow}
        caption="Click any menu option or type a key and press Enter to mirror the real mws tunnel pre-flight flow."
        toolbarExtra={(session, setState) => (
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1 text-[11px] font-medium"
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
    </div>
  );

  const agentContent = (
    <div className="space-y-4">
      <ConditionalNote
        variant="warning"
        condition="--stateless-http is a one-way flag in 0.6.2"
        detail="argparse registers --stateless-http with action='store_true', default=None. There is no --no-stateless-http negating flag — omit it on the CLI or set tunnel.stateless_http=false in config.json to stay stateful."
      />

      <CodeBlock
        label="Non-interactive launch (skip pre-flight menu)"
        language="powershell"
        code="mws tunnel --type ngrok --auth oauth --mode read_write --refresh-policy sliding --yes"
        compact
      />

      <CodeBlock
        label="Real failure: ngrok CLI missing from PATH (cli.py:2711)"
        language="powershell"
        code={`❌ Error: 'ngrok' CLI is not installed or not found in system PATH.
   'mws tunnel --type ngrok' requires ngrok to expose your local tools.`}
        compact
      />

      <CodeBlock
        label="Real failure: cloudflared CLI missing from PATH (cli.py:2791)"
        language="powershell"
        code={`❌ Error: 'cloudflared' CLI is not installed or not found in system PATH.
   'mws tunnel' requires Cloudflare Tunnel to expose your local tools to ChatGPT & Gemini.
   (Tip: or use '--provider ngrok' or '--provider direct')`}
        compact
      />

      <CodeBlock
        label="Real guard: --mode read_write with --auth none (cli.py:3167, 3293)"
        language="powershell"
        code={`# Non-interactive startup forces read_only and prints advisory:
⚠️  SECURITY ADVISORY: UNAUTHENTICATED PUBLIC TUNNEL (--auth none)
• Security Mode:    READ_ONLY (Forced by unauthenticated mode)

# Interactive menu option [3] rejects toggling to read_write:
⚠️  Security mode cannot be changed to 'read_write' in unauthenticated mode.`}
        compact
      />

      <CodeBlock
        label="Typo / invalid subcommand example (exit code 2)"
        language="powershell"
        code={`C:\\Users\\<your-profile>>mws tunnle --help
usage: mcp-win-stdio [-h] [--version] <command> ...
mcp-win-stdio: error: argument <command>: invalid choice: 'tunnle' (choose from 'server', 'guide', 'run', 'config', 'cfg', 'configure', 'doctor', 'list', 'status', 'update', 'upgrade', 'install', 'uninstall', 'workflow', 'wf', 'hub', 'tunnel', 'mcp', 'foreign')`}
        compact
      />
    </div>
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          Switch perspective to compare the interactive terminal menu with non-interactive flags.
        </p>
        <PerspectiveToggle layoutId="tunnel-page-perspective" />
      </div>

      <DualViewBlock user={userContent} agent={agentContent} />
    </div>
  );
}
