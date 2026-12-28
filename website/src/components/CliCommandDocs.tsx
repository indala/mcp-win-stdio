"use client";

import { useMemo } from "react";
import {
  createConfigFlow,
  createInstallFlow,
  createMcpFlow,
  createUninstallFlow,
} from "@/lib/terminal-flows";
import type { CliConditionalNote } from "@/data/cli";
import { DualViewBlock } from "@/components/DualViewBlock";
import { InteractiveTerminal } from "@/components/InteractiveTerminal";
import { ConditionalNote } from "@/components/ConditionalNote";
import { PerspectiveToggle } from "@/components/PerspectiveToggle";
import { CodeBlock } from "@/components/CodeBlock";

export type CliFlowSlug = "config" | "mcp" | "install" | "uninstall";

interface CliCommandDocsProps {
  slug: CliFlowSlug;
  conditionalNotes?: CliConditionalNote[];
}

const AGENT_EXAMPLES: Record<
  CliFlowSlug,
  { label: string; code: string; warning?: { condition: string; detail: string } }
> = {
  config: {
    label: "Non-interactive configuration inspection",
    code: "mws config view\nmws config set mode read_only --workspace",
    warning: {
      condition: "Read-only inspection commands",
      detail:
        "Prefer `mws config view` for scripted inspection. Interactive domain menus (`db`, `ssh`, `tsc`, `gateway`) prompt for values via stdin.",
    },
  },
  mcp: {
    label: "Non-interactive foreign server management",
    code: "mws mcp view\nmws mcp disable my-server\nmws mcp enable my-server",
    warning: {
      condition: "`mws mcp edit` is interactive-only in 0.6.2",
      detail:
        "There is no non-interactive JSON replacement flag on `mws mcp edit`. Agents should update `~/.mcp-win-stdio/foreign_mcp.json` or remove and re-add explicitly.",
    },
  },
  install: {
    label: "Non-interactive package install",
    code: "mws install all\nmws install explorer\nmws install git",
    warning: {
      condition: "Windows `git` / `gh` dependency prompts",
      detail:
        "Installing the `git` server on Windows may prompt to install `git` or `gh` via `winget` when those binaries are absent from PATH.",
    },
  },
  uninstall: {
    label: "Non-interactive package uninstall",
    code: "mws uninstall word\nmws uninstall all\nmws uninstall terminal",
    warning: {
      condition: "Current 0.6.2 menu omits `terminal` (cli.py:685-698)",
      detail:
        "The interactive `mws uninstall` menu lists 9 standalone servers (`excel` through `excel-db`) and omits `terminal`. Run `pip uninstall mcp-win-stdio-terminal` if needed.",
    },
  },
};

export function CliCommandDocs({ slug, conditionalNotes = [] }: CliCommandDocsProps) {
  const flow = useMemo(() => {
    switch (slug) {
      case "config":
        return createConfigFlow();
      case "mcp":
        return createMcpFlow();
      case "install":
        return createInstallFlow();
      case "uninstall":
        return createUninstallFlow();
    }
  }, [slug]);

  const agentCfg = AGENT_EXAMPLES[slug];

  const userContent = (
    <div className="space-y-4">
      <InteractiveTerminal
        // Each flow has its own state shape, handled generically inside InteractiveTerminal.
        flow={flow as never}
        caption={`Click any option or type a key and press Enter to mirror the real mws ${slug} menu.`}
      />
      {conditionalNotes.length > 0 && (
        <div className="grid gap-3 md:grid-cols-2">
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
      {agentCfg.warning && (
        <ConditionalNote
          variant="warning"
          condition={agentCfg.warning.condition}
          detail={agentCfg.warning.detail}
        />
      )}
      <CodeBlock
        label={agentCfg.label}
        language="powershell"
        code={agentCfg.code}
        compact
      />
    </div>
  );

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs" style={{ color: "var(--text-muted)" }}>
          Switch perspective to compare the interactive terminal menu with non-interactive commands.
        </p>
        <PerspectiveToggle layoutId={`${slug}-page-perspective`} />
      </div>
      <DualViewBlock user={userContent} agent={agentContent} />
    </div>
  );
}
