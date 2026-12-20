"use client";

import Link from "next/link";
import { Menu, X, ExternalLink } from "lucide-react";
import { SITE_INFO } from "@/data/mws";
import { GlobalSearch } from "@/components/GlobalSearch";
import { MwsLogo } from "@/components/MwsLogo";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";

interface NavbarProps {
  sidebarOpen?: boolean;
  onToggleSidebar?: () => void;
}

export function Navbar({ sidebarOpen = false, onToggleSidebar }: NavbarProps) {
  return (
    <header
      className="site-header sticky top-0 z-40 h-14 border-b border-border bg-background/85 backdrop-blur-xl"
    >
      <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between gap-3 px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-2.5">
          {onToggleSidebar && (
            <Button
              type="button"
              variant="outline"
              size="icon"
              onClick={onToggleSidebar}
              aria-label={sidebarOpen ? "Close documentation sidebar" : "Open documentation sidebar"}
              aria-expanded={sidebarOpen}
              className="h-8 w-8 shrink-0 lg:hidden"
            >
              {sidebarOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </Button>
          )}

          <Link
            href="/"
            className="flex shrink-0 items-center gap-2.5 text-foreground transition hover:opacity-90"
          >
            <MwsLogo className="h-7 w-7 shrink-0 shadow-sm" />
            <div className="flex flex-col leading-none">
              <span className="text-sm font-bold tracking-tight">mcp-win-stdio</span>
              <span
                className="font-mono text-[10px]"
                style={{ color: "var(--text-muted)" }}
              >
                mws gateway
              </span>
            </div>
          </Link>

          <span
            className="hidden rounded-full border border-border bg-muted px-2 py-0.5 font-mono text-[10px] font-medium sm:inline-block"
            style={{ color: "var(--accent-text)" }}
          >
            v{SITE_INFO.version}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <div className="hidden sm:block">
            <GlobalSearch />
          </div>
          <div className="sm:hidden">
            <GlobalSearch compact />
          </div>

          <ThemeToggle />

          <a
            href={SITE_INFO.pypiUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="hidden h-8 items-center gap-1 rounded-lg border border-border bg-background px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-muted sm:inline-flex"
          >
            PyPI
            <ExternalLink className="h-3 w-3 opacity-70" />
          </a>

          <a
            href={SITE_INFO.githubUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-sky-500 px-3 text-xs font-semibold text-slate-950 transition hover:bg-sky-400"
          >
            GitHub
            <ExternalLink className="h-3 w-3" />
          </a>
        </div>
      </div>
    </header>
  );
}
