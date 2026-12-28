import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Documentation",
  description:
    "Overview, setup guides, built-in MCP servers, CLI commands, architecture, security model, and real captured demos for mcp-win-stdio.",
  alternates: {
    canonical: "/docs",
  },
};

export default function DocsLayout({ children }: { children: React.ReactNode }) {
  return children;
}
