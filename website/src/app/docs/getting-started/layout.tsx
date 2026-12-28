import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Get Started & Client Setup",
  description:
    "Install mcp-win-stdio on Windows, run mws doctor, configure VS Code, GitHub Copilot CLI, Claude, Codex (TOML), Gemini, Cursor, Windsurf, Kiro, or OpenCode, and run your first task.",
  alternates: {
    canonical: "/docs/getting-started",
  },
};

export default function GettingStartedLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
