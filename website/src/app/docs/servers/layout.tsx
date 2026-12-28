import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Built-in MCP Servers",
  description:
    "Explore all 11 modular mcp-win-stdio servers (git, excel, word, db, excel-db, ssh, explorer, tsc, rag, arch, terminal) with 255 searchable capabilities.",
  alternates: {
    canonical: "/docs/servers",
  },
};

export default function ServersLayout({ children }: { children: React.ReactNode }) {
  return children;
}
