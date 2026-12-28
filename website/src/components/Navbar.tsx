"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Menu, X, ExternalLink } from "lucide-react";
import { SITE_INFO } from "@/data/mws";
import { GlobalSearch } from "@/components/GlobalSearch";
import { MwsLogo } from "@/components/MwsLogo";
import { ThemeToggle } from "@/components/ThemeToggle";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const NAV_LINKS = [
  { href: "/docs", label: "Docs", exact: true },
  { href: "/docs/getting-started", label: "Get Started" },
  { href: "/docs/servers", label: "Servers" },
  { href: "/docs/cli", label: "CLI" },
  { href: "/docs/demos", label: "Demos" },
  { href: "/docs/architecture", label: "Architecture" },
  { href: "/docs/security", label: "Security" },
];

interface NavbarProps {
  sidebarOpen?: boolean;
  onToggleSidebar?: () => void;
  showSidebarToggle?: boolean;
}

export function Navbar({
  sidebarOpen = false,
  onToggleSidebar,
  showSidebarToggle = true,
}: NavbarProps) {
  const pathname = usePathname();

  return (
    <header
      className="site-header sticky top-0 z-40 h-14 border-b border-border bg-background/85 backdrop-blur-xl"
    >
      <div className="mx-auto flex h-full max-w-360 items-center justify-between gap-3 px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-4">
          <div className="flex min-w-0 items-center gap-2.5">
            {showSidebarToggle && onToggleSidebar && (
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
              className="hidden rounded-full border border-border bg-muted px-2 py-0.5 font-mono text-[10px] font-medium xl:inline-block"
              style={{ color: "var(--accent-text)" }}
            >
              v{SITE_INFO.version}
            </span>
          </div>

          <nav aria-label="Primary" className="hidden items-center gap-1 md:flex">
            {NAV_LINKS.map((link) => {
              const active = link.exact
                ? pathname === link.href
                : pathname === link.href || pathname.startsWith(`${link.href}/`);
              return (
                <Link
                  key={link.href}
                  href={link.href}
                  className={cn(
                    "rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors",
                    active
                      ? "bg-muted text-foreground"
                      : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                  )}
                >
                  {link.label}
                </Link>
              );
            })}
          </nav>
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
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-sky-600 px-3 text-xs font-semibold text-white transition hover:bg-sky-500 dark:bg-sky-500 dark:text-slate-950 dark:hover:bg-sky-400"
          >
            GitHub
            <ExternalLink className="h-3 w-3" />
          </a>
        </div>
      </div>
    </header>
  );
}
