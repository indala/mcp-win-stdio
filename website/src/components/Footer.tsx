import { MwsLogo } from "@/components/MwsLogo";
import { SITE_INFO } from "@/data/mws";

export function Footer() {
  return (
    <footer
      className="border-t"
      style={{
        borderColor: "var(--border)",
        backgroundColor: "var(--surface-band)",
      }}
    >
      <div className="mx-auto flex max-w-360 flex-col items-start justify-between gap-4 px-4 py-6 sm:flex-row sm:items-center sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <div className="footer-brand inline-flex items-center gap-2">
            <MwsLogo className="h-6 w-6 shrink-0" />
            <span className="text-xs font-bold tracking-tight" style={{ color: "var(--text)" }}>
              {SITE_INFO.name}
            </span>
          </div>
          <span className="text-xs" style={{ color: "var(--text-muted)" }}>
            · v{SITE_INFO.version} · Python {SITE_INFO.pythonVersion} · {SITE_INFO.license} License · © {new Date().getFullYear()} {SITE_INFO.author}
          </span>
        </div>

        <code
          className="rounded-md border px-2.5 py-1 font-mono text-[11px]"
          style={{
            borderColor: "var(--border-strong)",
            backgroundColor: "var(--surface)",
            color: "var(--text-secondary)",
          }}
        >
          pip install mcp-win-stdio
        </code>
      </div>
    </footer>
  );
}
