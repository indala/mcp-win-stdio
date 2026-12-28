"use client";

import { useMemo } from "react";
import {
  createConfigFlow,
  createInstallFlow,
  createMcpFlow,
  createUninstallFlow,
} from "@/lib/terminal-flows";
import type { CliConditionalNote } from "@/data/cli";
import { InteractiveTerminal } from "@/components/InteractiveTerminal";
import { ConditionalNote } from "@/components/ConditionalNote";

export type CliFlowSlug = "config" | "mcp" | "install" | "uninstall";

interface CliCommandDocsProps {
  slug: CliFlowSlug;
  conditionalNotes?: CliConditionalNote[];
}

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

  return (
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
}
