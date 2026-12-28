import type { Metadata } from "next";
import { getServerToolCounts } from "@/lib/tool-counts";

const { totalServers, totalTools } = getServerToolCounts();

export const metadata: Metadata = {
  title: "Built-in MCP Servers",
  description: `Explore all ${totalServers} modular mcp-win-stdio servers (git, excel, word, db, excel-db, ssh, explorer, tsc, rag, arch, terminal) with ${totalTools} searchable capabilities.`,
  alternates: {
    canonical: "/docs/servers",
  },
};

export default function ServersLayout({ children }: { children: React.ReactNode }) {
  return children;
}
