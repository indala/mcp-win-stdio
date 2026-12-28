"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  BookOpen,
  Blocks,
  ChevronDown,
  Download,
  Home,
  Layers,
  Shield,
  Terminal,
  X,
} from "lucide-react";
import { ALL_SERVERS, SERVER_META } from "@/data/servers";
import { CLI_COMMANDS } from "@/data/cli";
import { SITE_INFO } from "@/data/mws";
import { PerspectiveToggle } from "@/components/PerspectiveToggle";

interface SidebarProps {
  mobileOpen: boolean;
  onClose: () => void;
}

interface NavItem {
  href: string;
  label: string;
  badge?: string | number;
  exact?: boolean;
}

function SidebarSectionHeader({
  step,
  title,
  icon,
  collapsible,
  open,
  onToggle,
}: {
  step: string;
  title: string;
  icon: React.ReactNode;
  collapsible?: boolean;
  open?: boolean;
  onToggle?: () => void;
}) {
  const inner = (
    <div className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5">
      <div className="flex items-center gap-2">
        <span
          className="font-mono text-[10px] font-semibold tabular-nums"
          style={{ color: "var(--text-muted)" }}
        >
          {step}
        </span>
        <span style={{ color: "var(--accent-text)" }}>{icon}</span>
        <span
          className="text-[11px] font-semibold uppercase tracking-wider"
          style={{ color: "var(--text-secondary)" }}
        >
          {title}
        </span>
      </div>
      {collapsible && (
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 transition-transform duration-200 ${
            open ? "rotate-0" : "-rotate-90"
          }`}
          style={{ color: "var(--text-muted)" }}
        />
      )}
    </div>
  );

  if (collapsible && onToggle) {
    return (
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="w-full rounded-lg transition-colors hover:bg-[var(--surface-subtle)]"
      >
        {inner}
      </button>
    );
  }

  return <div>{inner}</div>;
}

function SidebarLink({
  item,
  active,
  nested = false,
  layoutPrefix,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  nested?: boolean;
  layoutPrefix: string;
  onNavigate?: () => void;
}) {
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      className={`group relative flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors ${
        nested ? "ml-3 pl-3" : ""
      }`}
      style={{
        color: active ? "var(--accent-text)" : "var(--text-muted)",
        fontWeight: active ? 600 : 500,
      }}
    >
      {active && (
        <motion.span
          layoutId={`${layoutPrefix}-active-pill`}
          transition={{ type: "spring", stiffness: 420, damping: 34 }}
          className="absolute inset-0 -z-0 rounded-lg border"
          style={{
            backgroundColor: "var(--accent-soft)",
            borderColor: "var(--accent-border)",
          }}
        />
      )}
      <span className="relative z-10 truncate transition-colors group-hover:text-[var(--text)]">
        {item.label}
      </span>
      {item.badge !== undefined && (
        <span
          className="relative z-10 shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[10px] tabular-nums"
          style={{
            backgroundColor: active ? "var(--surface)" : "var(--surface-subtle)",
            color: active ? "var(--accent-text)" : "var(--text-muted)",
          }}
        >
          {item.badge}
        </span>
      )}
    </Link>
  );
}

function SidebarContent({
  layoutPrefix,
  onNavigate,
}: {
  layoutPrefix: string;
  onNavigate?: () => void;
}) {
  const pathname = usePathname();
  const isServersRoute = pathname.startsWith("/docs/servers");
  const isCliRoute = pathname.startsWith("/docs/cli");

  const [serversOpen, setServersOpen] = useState(true);
  const [cliOpen, setCliOpen] = useState(isCliRoute);

  useEffect(() => {
    if (isServersRoute) setServersOpen(true);
    if (isCliRoute) setCliOpen(true);
  }, [isServersRoute, isCliRoute]);

  const serverItems: NavItem[] = ALL_SERVERS.map((srv) => ({
    href: `/docs/servers/${srv.slug}`,
    label: SERVER_META[srv.slug]?.name ?? srv.title,
    badge: undefined,
  }));

  const cliItems: NavItem[] = CLI_COMMANDS.map((cmd) => ({
    href: `/docs/cli/${cmd.slug}`,
    label: `mws ${cmd.name}`,
  }));

  return (
    <nav aria-label="Documentation navigation" className="flex flex-col gap-5 px-3 py-5">
      {/* Global Documentation Perspective Toggle */}
      <div className="px-1">
        <PerspectiveToggle
          compact
          layoutId={`${layoutPrefix}-perspective`}
          label="Documentation view perspective"
        />
      </div>

      {/* 01: Getting Started */}
      <div className="space-y-1">
        <SidebarSectionHeader
          step="01"
          title="Getting Started"
          icon={<BookOpen className="h-3.5 w-3.5" />}
        />
        <div className="mt-1 flex flex-col gap-0.5">
          <Link
            href="/docs"
            onClick={onNavigate}
            aria-current={pathname === "/docs" ? "page" : undefined}
            className="group relative flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
            style={{
              color: pathname === "/docs" ? "var(--accent-text)" : "var(--text-muted)",
              fontWeight: pathname === "/docs" ? 600 : 500,
            }}
          >
            {pathname === "/docs" && (
              <motion.span
                layoutId={`${layoutPrefix}-active-pill`}
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
                className="absolute inset-0 -z-0 rounded-lg border"
                style={{
                  backgroundColor: "var(--accent-soft)",
                  borderColor: "var(--accent-border)",
                }}
              />
            )}
            <Home className="relative z-10 h-3.5 w-3.5 shrink-0" />
            <span className="relative z-10 group-hover:text-[var(--text)]">
              Overview
            </span>
          </Link>

          <Link
            href="/docs/getting-started"
            onClick={onNavigate}
            aria-current={pathname.startsWith("/docs/getting-started") ? "page" : undefined}
            className="group relative flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
            style={{
              color: pathname.startsWith("/docs/getting-started") ? "var(--accent-text)" : "var(--text-muted)",
              fontWeight: pathname.startsWith("/docs/getting-started") ? 600 : 500,
            }}
          >
            {pathname.startsWith("/docs/getting-started") && (
              <motion.span
                layoutId={`${layoutPrefix}-active-pill`}
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
                className="absolute inset-0 -z-0 rounded-lg border"
                style={{
                  backgroundColor: "var(--accent-soft)",
                  borderColor: "var(--accent-border)",
                }}
              />
            )}
            <Download className="relative z-10 h-3.5 w-3.5 shrink-0" />
            <span className="relative z-10 group-hover:text-[var(--text)]">
              Getting Started
            </span>
          </Link>
          <SidebarLink
            item={{
              href: "/docs/demos",
              label: "Real Demos",
              badge: "live log",
            }}
            active={pathname.startsWith("/docs/demos")}
            layoutPrefix={layoutPrefix}
            onNavigate={onNavigate}
          />
        </div>
      </div>

      {/* 02: Features & Servers */}
      <div className="space-y-1">
        <SidebarSectionHeader
          step="02"
          title="Features & Servers"
          icon={<Blocks className="h-3.5 w-3.5" />}
          collapsible
          open={serversOpen}
          onToggle={() => setServersOpen((v) => !v)}
        />
        <div className="mt-1 flex flex-col gap-0.5">
          <SidebarLink
            item={{
              href: "/docs/servers",
              label: "All Servers",
              badge: serverItems.length,
              exact: true,
            }}
            active={pathname === "/docs/servers"}
            layoutPrefix={layoutPrefix}
            onNavigate={onNavigate}
          />
          <AnimatePresence initial={false}>
            {serversOpen && (
              <motion.div
                initial={{ opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: "auto" }}
                exit={{ opacity: 0, height: 0 }}
                transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                className="overflow-hidden"
              >
                <div
                  className="ml-3 mt-0.5 flex flex-col gap-0.5 border-l pl-2"
                  style={{ borderColor: "var(--border)" }}
                >
                  {serverItems.map((item) => (
                    <SidebarLink
                      key={item.href}
                      item={item}
                      active={pathname === item.href}
                      layoutPrefix={layoutPrefix}
                      onNavigate={onNavigate}
                    />
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* 03: CLI Reference */}
      <div className="space-y-1">
        <SidebarSectionHeader
          step="03"
          title="CLI Reference"
          icon={<Terminal className="h-3.5 w-3.5" />}
          collapsible
          open={cliOpen}
          onToggle={() => setCliOpen((v) => !v)}
        />
        <div className="mt-1 flex flex-col gap-0.5">
          <SidebarLink
            item={{
              href: "/docs/cli",
              label: "CLI Overview",
              badge: cliItems.length,
              exact: true,
            }}
            active={pathname === "/docs/cli"}
            layoutPrefix={layoutPrefix}
            onNavigate={onNavigate}
          />
          <AnimatePresence initial={false}>
            {cliOpen && (
              <motion.div
                initial={{ opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: "auto" }}
                exit={{ opacity: 0, height: 0 }}
                transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                className="overflow-hidden"
              >
                <div
                  className="ml-3 mt-0.5 flex flex-col gap-0.5 border-l pl-2"
                  style={{ borderColor: "var(--border)" }}
                >
                  {cliItems.map((item) => (
                    <SidebarLink
                      key={item.href}
                      item={item}
                      active={pathname === item.href}
                      layoutPrefix={layoutPrefix}
                      onNavigate={onNavigate}
                    />
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* 04: Architecture & Security */}
      <div className="space-y-1">
        <SidebarSectionHeader
          step="04"
          title="Concepts"
          icon={<Layers className="h-3.5 w-3.5" />}
        />
        <div className="mt-1 flex flex-col gap-0.5">
          <Link
            href="/docs/architecture"
            onClick={onNavigate}
            aria-current={pathname.startsWith("/docs/architecture") ? "page" : undefined}
            className="group relative flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
            style={{
              color: pathname.startsWith("/docs/architecture")
                ? "var(--accent-text)"
                : "var(--text-muted)",
              fontWeight: pathname.startsWith("/docs/architecture") ? 600 : 500,
            }}
          >
            {pathname.startsWith("/docs/architecture") && (
              <motion.span
                layoutId={`${layoutPrefix}-active-pill`}
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
                className="absolute inset-0 -z-0 rounded-lg border"
                style={{
                  backgroundColor: "var(--accent-soft)",
                  borderColor: "var(--accent-border)",
                }}
              />
            )}
            <Layers className="relative z-10 h-3.5 w-3.5 shrink-0" />
            <span className="relative z-10 group-hover:text-[var(--text)]">
              Architecture
            </span>
          </Link>

          <Link
            href="/docs/security"
            onClick={onNavigate}
            aria-current={pathname.startsWith("/docs/security") ? "page" : undefined}
            className="group relative flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors"
            style={{
              color: pathname.startsWith("/docs/security")
                ? "var(--accent-text)"
                : "var(--text-muted)",
              fontWeight: pathname.startsWith("/docs/security") ? 600 : 500,
            }}
          >
            {pathname.startsWith("/docs/security") && (
              <motion.span
                layoutId={`${layoutPrefix}-active-pill`}
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
                className="absolute inset-0 -z-0 rounded-lg border"
                style={{
                  backgroundColor: "var(--accent-soft)",
                  borderColor: "var(--accent-border)",
                }}
              />
            )}
            <Shield className="relative z-10 h-3.5 w-3.5 shrink-0" />
            <span className="relative z-10 group-hover:text-[var(--text)]">
              Security &amp; Tunnels
            </span>
          </Link>
        </div>
      </div>

      {/* Subtle footer metadata inside sidebar */}
      <div
        className="mt-2 rounded-xl border px-3 py-2.5"
        style={{
          backgroundColor: "var(--surface-subtle)",
          borderColor: "var(--border)",
        }}
      >
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-mono font-semibold" style={{ color: "var(--text)" }}>
            v{SITE_INFO.version}
          </span>
          <span style={{ color: "var(--text-muted)" }}>Python {SITE_INFO.pythonVersion}</span>
        </div>
        <p className="mt-1 font-mono text-[10px]" style={{ color: "var(--text-muted)" }}>
          11 modular servers · Windows 10/11
        </p>
      </div>
    </nav>
  );
}

export function Sidebar({ mobileOpen, onClose }: SidebarProps) {
  useEffect(() => {
    if (!mobileOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [mobileOpen, onClose]);

  return (
    <>
      {/* Desktop Sticky Sidebar */}
      <aside
        className="hidden shrink-0 border-r lg:block lg:w-64"
        style={{
          borderColor: "var(--border)",
          backgroundColor: "var(--bg)",
        }}
      >
        <div className="sticky top-14 h-[calc(100vh-3.5rem)] overflow-y-auto overscroll-contain">
          <SidebarContent layoutPrefix="desktop-sidebar" />
        </div>
      </aside>

      {/* Mobile Slide-Over Drawer */}
      <AnimatePresence>
        {mobileOpen && (
          <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Documentation sidebar">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
              onClick={onClose}
              className="absolute inset-0 bg-slate-950/50 backdrop-blur-xs"
            />
            <motion.aside
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 360, damping: 36 }}
              className="relative flex h-full w-72 max-w-[85vw] flex-col border-r shadow-2xl"
              style={{
                backgroundColor: "var(--bg)",
                borderColor: "var(--border-strong)",
              }}
            >
              <div
                className="flex h-14 shrink-0 items-center justify-between border-b px-4"
                style={{ borderColor: "var(--border)" }}
              >
                <span
                  className="text-xs font-semibold uppercase tracking-wider"
                  style={{ color: "var(--text-secondary)" }}
                >
                  Documentation
                </span>
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Close sidebar"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors hover:bg-[var(--surface-subtle)]"
                  style={{
                    borderColor: "var(--border)",
                    color: "var(--text-secondary)",
                  }}
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="flex-1 overflow-y-auto overscroll-contain">
                <SidebarContent layoutPrefix="mobile-sidebar" onNavigate={onClose} />
              </div>
            </motion.aside>
          </div>
        )}
      </AnimatePresence>
    </>
  );
}
