"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, ArrowUp, List } from "lucide-react";

export const PAGES = [
  { href: "/docs", label: "Overview" },
  { href: "/docs/getting-started", label: "Get Started" },
  { href: "/docs/servers", label: "Servers" },
  { href: "/docs/cli", label: "CLI" },
  { href: "/docs/demos", label: "Demos" },
  { href: "/docs/architecture", label: "Architecture" },
  { href: "/docs/security", label: "Security" },
];

export function MobileStrip() {
  return (
    <nav aria-label="Sections" className="flex gap-1 overflow-x-auto border-b border-border px-3 py-2 md:hidden">
      {PAGES.map((p) => (
        <Link key={p.href} href={p.href} className="shrink-0 rounded-md px-3 py-1.5 text-xs font-medium text-muted-foreground hover:bg-muted">
          {p.label}
        </Link>
      ))}
    </nav>
  );
}

export function Pager() {
  const pathname = usePathname();
  const i = PAGES.findIndex((p) => p.href === pathname);
  if (i < 0) return null;
  const prev = PAGES[i - 1];
  const next = PAGES[i + 1];
  return (
    <nav aria-label="Previous and next page" className="mx-auto flex w-full max-w-6xl justify-between gap-3 px-4 pb-12 sm:px-6 lg:px-8">
      {prev ? (
        <Link href={prev.href} className="card card-hover flex items-center gap-2 px-4 py-3 text-sm font-semibold">
          <ArrowLeft className="h-4 w-4" /> {prev.label}
        </Link>
      ) : <span />}
      {next && (
        <Link href={next.href} className="card card-hover flex items-center gap-2 px-4 py-3 text-sm font-semibold">
          {next.label} <ArrowRight className="h-4 w-4" />
        </Link>
      )}
    </nav>
  );
}

export function FloatingTools() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<HTMLElement[]>([]);
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 500);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  const toggle = () => {
    setItems(Array.from(document.querySelectorAll<HTMLElement>("#main-content h2")));
    setOpen((v) => !v);
  };
  const current = items.filter((h) => h.getBoundingClientRect().top < 120).pop();
  const go = (h: HTMLElement) => {
    h.style.scrollMarginTop = "72px";
    h.scrollIntoView({ block: "start" });
    setOpen(false);
  };
  const btn = "flex h-10 items-center gap-2 rounded-full border border-border bg-card px-3 text-xs font-semibold shadow-lg hover:bg-muted";

  return (
    <div className="fixed bottom-4 right-4 z-30 flex flex-col items-end gap-2">
      {open && (
        <ul className="card page-enter max-h-[60vh] w-64 overflow-y-auto p-2 shadow-xl">
          {items.length === 0 && <li className="px-2 py-1.5 text-xs">No sections on this page</li>}
          {items.map((h, i) => (
            <li key={i}>
              <button type="button" onClick={() => go(h)} className={`w-full rounded-md px-2 py-1.5 text-left text-xs hover:bg-muted ${h === current ? "bg-muted font-semibold" : ""}`}>
                {h.textContent}
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex gap-2">
        {scrolled && (
          <button type="button" aria-label="Back to top" className={btn} onClick={() => window.scrollTo({ top: 0 })}>
            <ArrowUp className="h-4 w-4" />
          </button>
        )}
        <button type="button" aria-expanded={open} className={btn} onClick={toggle}>
          <List className="h-4 w-4" /> On this page
        </button>
      </div>
    </div>
  );
}
