import type { Metadata } from "next";
import {
  AlertTriangle,
  CheckCircle2,
  EyeOff,
  Filter,
  Globe,
  KeyRound,
  Lock,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { SectionReveal } from "@/components/MotionPrimitives";
import { SITE_INFO } from "@/data/mws";

export const metadata: Metadata = {
  title: "Security & Remote Access",
  description:
    "Security model, permission ceilings, tool scope filters, session isolation, secret redaction, explicit limitations, and mws tunnel OAuth 2.0 PKCE + TOTP MFA.",
  alternates: {
    canonical: "/docs/security",
  },
};

export default function SecurityPage() {
  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider text-emerald-400">
          Security &amp; Transport
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
          Defense-in-Depth &amp; Remote Access
        </h1>
        <p className="mt-4 text-base leading-relaxed text-slate-400">
          MWS defaults to <strong className="text-slate-200">local-first stdio</strong> with zero
          open network ports. When remote access is explicitly enabled via{" "}
          <code className="text-sky-300">mws tunnel</code>, authentication, permission ceilings,
          and request-scoped filters work together at the gateway boundary.
        </p>
      </div>

      {/* Permission Modes */}
      <SectionReveal className="mt-12 grid gap-5 md:grid-cols-2">
        <div className="card border-emerald-500/30 p-6">
          <div className="flex items-center gap-2 text-emerald-400">
            <ShieldCheck className="h-5 w-5" />
            <h2 className="text-lg font-semibold text-slate-100">
              <code className="font-mono text-emerald-300">read_only</code> Mode
            </h2>
          </div>
          <p className="mt-2 text-sm leading-relaxed text-slate-400">
            Default ceiling for remote tunnels. Allows only tools classified by the gateway as safe
            reads.
          </p>
          <ul className="mt-4 space-y-2 text-xs text-slate-300">
            <li>• Third-party foreign MCP tools <strong className="text-emerald-300">fail closed</strong> because MWS cannot statically prove they are read-only.</li>
            <li>• Blocks mutating child operations and write-capable workflows.</li>
          </ul>
        </div>

        <div className="card border-amber-500/30 p-6">
          <div className="flex items-center gap-2 text-amber-400">
            <ShieldAlert className="h-5 w-5" />
            <h2 className="text-lg font-semibold text-slate-100">
              <code className="font-mono text-amber-300">read_write</code> Mode
            </h2>
          </div>
          <p className="mt-2 text-sm leading-relaxed text-slate-400">
            Enables mutating operations where otherwise permitted and allows foreign MCP proxy
            calls.
          </p>
          <ul className="mt-4 space-y-2 text-xs text-slate-300">
            <li>• Remote access in <code className="text-amber-200">read_write</code> mode strictly requires authentication.</li>
            <li>• Still constrained by tool scope filters and invocation-time gateway policies.</li>
          </ul>
        </div>
      </SectionReveal>

      {/* Layered Controls */}
      <section className="mt-14">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          Layered Gateway Controls
        </h2>
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[
            {
              icon: Filter,
              title: "Tool Scope Filters",
              desc: "Allow/disallow specific servers and tools—enforced on calls, not just discovery. Honors disallow_tools for gateway meta-tools.",
            },
            {
              icon: Lock,
              title: "Trusted Session ID",
              desc: "Derived from transport stream lifetime, never caller-supplied headers or arguments. Missing identity fails closed.",
            },
            {
              icon: KeyRound,
              title: "Artifact Ownership",
              desc: "128-bit random handles bound to creating principal and session. Cross-principal or cross-session reads are denied.",
            },
            {
              icon: EyeOff,
              title: "Output Redaction",
              desc: "Masks configured secret-named env values and common structured token patterns before returning results.",
            },
          ].map((ctrl) => {
            const Icon = ctrl.icon;
            return (
              <div key={ctrl.title} className="card p-5">
                <Icon className="h-5 w-5" style={{ color: "var(--accent-text)" }} />
                <h3 className="mt-3 text-sm font-semibold text-foreground">{ctrl.title}</h3>
                <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{ctrl.desc}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Remote Access & Tunnel */}
      <SectionReveal className="mt-16 rounded-2xl border border-border bg-card p-6 sm:p-8">
        <div className="flex items-center gap-2" style={{ color: "var(--accent-text)" }}>
          <Globe className="h-5 w-5" />
          <span className="font-mono text-xs uppercase tracking-wider">Remote Access</span>
        </div>
        <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground">
          Streamable HTTP Tunnel (<code style={{ color: "var(--accent-text)" }}>mws tunnel</code>)
        </h2>
        <p className="mt-3 max-w-3xl text-sm leading-relaxed text-muted-foreground">
          Bridge a remote web MCP client to your local gateway explicitly over Streamable HTTP
          using Cloudflare, ngrok, or HTTPS setup. Tunnel middleware clones the tool-scope filter per
          request and revokes it after streaming responses finish.
        </p>

        <div className="mt-6 grid gap-4 md:grid-cols-2">
          <CodeBlock
            label="Start OAuth-protected remote tunnel"
            language="powershell"
            code={`mws tunnel --auth oauth`}
          />
          <div className="rounded-xl border border-border bg-muted/40 p-4 text-xs leading-relaxed text-foreground/90">
            <div className="font-semibold text-foreground">Supported Authentication &amp; 0.6.2 Controls</div>
            <ul className="mt-2 space-y-1.5 text-muted-foreground">
              <li>• <strong className="text-foreground">Bearer authentication</strong> for token-based clients</li>
              <li>• <strong className="text-foreground">OAuth 2.0 PKCE</strong> with host-owner approval PIN</li>
              <li>• <strong className="text-foreground">Configurable TOTP MFA</strong> (secrets protected via Windows DPAPI)</li>
              <li>• <strong className="text-foreground">0.6.2 session &amp; refresh controls:</strong> opt-in one-way <code className="font-mono">--stateless-http</code>, <code className="font-mono">--refresh-policy</code> (<code className="font-mono">rotating|sliding</code>), and <code className="font-mono">--client-refresh-policies</code></li>
            </ul>
            <a
              href="/docs/cli/tunnel"
              className="mt-3 inline-block font-medium underline underline-offset-4"
              style={{ color: "var(--accent-text)" }}
            >
              Open interactive mws tunnel simulator (User View &amp; Agent View) →
            </a>
          </div>
        </div>
      </SectionReveal>

      {/* Clear Trust Matrix: What MWS Protects vs. What It Doesn't */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          What MWS Protects vs. What It Doesn&apos;t
        </h2>
        <p className="mt-2 max-w-3xl text-sm leading-relaxed text-muted-foreground">
          We prefer being clear about exact boundaries instead of overclaiming security guarantees.
        </p>

        <div className="mt-6 grid gap-5 md:grid-cols-2">
          <div className="card border-emerald-500/25 bg-emerald-500/[0.03] p-6">
            <h3 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-emerald-400">
              <CheckCircle2 className="h-4 w-4" />
              What MWS actively enforces
            </h3>
            <ul className="mt-4 space-y-3 text-xs leading-relaxed text-slate-200">
              <li className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                <span>Local-first stdio transport with zero open network ports by default.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                <span>Invocation-time <code className="text-emerald-300">read_only</code> / <code className="text-emerald-300">read_write</code> ceilings and scope filters.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                <span>Separate child-server processes with clean shutdown and session-scoped context.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                <span>Authenticated remote tunnels (Bearer, OAuth 2.0 PKCE, optional DPAPI-protected TOTP MFA).</span>
              </li>
              <li className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                <span>Secret masking for configured env values and known token formats in responses.</span>
              </li>
            </ul>
          </div>

          <div className="card border-amber-500/25 bg-amber-500/[0.03] p-6">
            <h3 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-wider text-amber-300">
              <XCircle className="h-4 w-4" />
              What MWS does not claim to do
            </h3>
            <ul className="mt-4 space-y-3 text-xs leading-relaxed text-slate-300">
              <li className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>Not an OS-level kernel sandbox, VM, or container boundary.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>Not multi-tenant isolation between untrusted OS users—child processes run as your host user.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>Cannot guarantee catching arbitrary unprefixed secrets inside free-form command output.</span>
              </li>
              <li className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span>Cannot statically prove third-party MCP servers are read-only (so they fail closed in remote <code className="text-amber-200">read_only</code> mode).</span>
              </li>
              <li className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                <span><code className="text-slate-200">MWS_TERMINAL_ALLOWED_ROOTS</code> must be set explicitly when a terminal path allowlist is desired.</span>
              </li>
            </ul>
          </div>
        </div>

        <p className="mt-5 text-xs text-slate-400">
          For the complete threat model and reporting instructions, see{" "}
          <a
            href={`${SITE_INFO.githubUrl}/blob/main/docs/security-architecture.md`}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sky-300 underline hover:text-sky-200"
          >
            docs/security-architecture.md
          </a>{" "}
          and{" "}
          <a
            href={`${SITE_INFO.githubUrl}/blob/main/SECURITY.md`}
            target="_blank"
            rel="noopener noreferrer"
            className="text-sky-300 underline hover:text-sky-200"
          >
            SECURITY.md
          </a>
          .
        </p>
      </section>
    </div>
  );
}
