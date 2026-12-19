import Link from "next/link";
import { Terminal } from "lucide-react";
import { SITE_INFO } from "@/data/mws";

export function Footer() {
  return (
    <footer className="border-t border-slate-800/80 bg-[#050811]">
      <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid gap-10 md:grid-cols-4">
          <div className="md:col-span-2">
            <Link href="/" className="inline-flex items-center gap-2.5 text-slate-100">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-sky-400/30 bg-sky-500/10 text-sky-400">
                <Terminal className="h-4 w-4" />
              </span>
              <span className="font-semibold tracking-tight">{SITE_INFO.name}</span>
            </Link>
            <p className="mt-3 max-w-md text-sm leading-relaxed text-slate-400">
              A unified, local-first Model Context Protocol (MCP) gateway and modular
              server suite for Windows AI development environments. Open source under
              the {SITE_INFO.license} license.
            </p>
            <p className="mt-4 font-mono text-xs text-slate-500">
              Python {SITE_INFO.pythonVersion} · v{SITE_INFO.version} · Built by {SITE_INFO.author}
            </p>
          </div>

          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Documentation
            </h3>
            <ul className="mt-4 space-y-2.5 text-sm text-slate-400">
              <li>
                <Link href="/architecture" className="transition hover:text-sky-300">
                  Architecture Guide
                </Link>
              </li>
              <li>
                <Link href="/servers" className="transition hover:text-sky-300">
                  Servers &amp; Tools
                </Link>
              </li>
              <li>
                <Link href="/docs" className="transition hover:text-sky-300">
                  Getting Started &amp; CLI
                </Link>
              </li>
              <li>
                <Link href="/security" className="transition hover:text-sky-300">
                  Security &amp; Tunnels
                </Link>
              </li>
            </ul>
          </div>

          <div>
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Project
            </h3>
            <ul className="mt-4 space-y-2.5 text-sm text-slate-400">
              <li>
                <a
                  href={SITE_INFO.githubUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="transition hover:text-sky-300"
                >
                  GitHub Repository
                </a>
              </li>
              <li>
                <a
                  href={SITE_INFO.pypiUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="transition hover:text-sky-300"
                >
                  PyPI Package
                </a>
              </li>
              <li>
                <a
                  href={`${SITE_INFO.githubUrl}/blob/main/docs/architecture.md`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="transition hover:text-sky-300"
                >
                  architecture.md
                </a>
              </li>
              <li>
                <a
                  href={`${SITE_INFO.githubUrl}/blob/main/LICENSE`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="transition hover:text-sky-300"
                >
                  MIT License
                </a>
              </li>
            </ul>
          </div>
        </div>

        <div className="mt-10 flex flex-col items-start justify-between gap-4 border-t border-slate-800/80 pt-6 text-xs text-slate-500 sm:flex-row sm:items-center">
          <p>© {new Date().getFullYear()} {SITE_INFO.author}. Open source (MIT).</p>
          <p className="font-mono">pip install mcp-win-stdio</p>
        </div>
      </div>
    </footer>
  );
}
