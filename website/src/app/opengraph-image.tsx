import { ImageResponse } from "next/og";
import { SITE_INFO } from "@/data/mws";

export const runtime = "nodejs";
export const alt = "mcp-win-stdio — Developer workspace infrastructure for AI agents";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpenGraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          height: "100%",
          width: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          background: "linear-gradient(135deg, #060a13 0%, #0b1528 55%, #071923 100%)",
          padding: "64px",
          fontFamily: "system-ui, sans-serif",
          color: "#f8fafc",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "18px" }}>
          <div
            style={{
              width: "52px",
              height: "52px",
              borderRadius: "14px",
              background: "linear-gradient(135deg, #00d4ff, #2563eb 55%, #7c6af6)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "24px",
              fontWeight: 700,
              color: "#ffffff",
            }}
          >
            M
          </div>
          <span style={{ fontSize: "26px", fontWeight: 700, letterSpacing: "-0.02em" }}>
            {SITE_INFO.name}
          </span>
          <span
            style={{
              fontSize: "18px",
              padding: "6px 14px",
              borderRadius: "9999px",
              border: "1px solid rgba(56, 189, 248, 0.35)",
              background: "rgba(14, 165, 233, 0.14)",
              color: "#7dd3fc",
            }}
          >
            v{SITE_INFO.version} · Windows 10/11
          </span>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "20px", maxWidth: "960px" }}>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              fontSize: "64px",
              fontWeight: 800,
              lineHeight: 1.08,
              letterSpacing: "-0.03em",
            }}
          >
            <span>Give your AI agents a complete&nbsp;</span>
            <span style={{ color: "#38bdf8" }}>developer workspace</span>
          </div>
          <div style={{ fontSize: "26px", color: "#cbd5e1", lineHeight: 1.4 }}>
            11 modular MCP servers · On-demand discovery · Local-first stdio security.
          </div>
        </div>

        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            borderTop: "1px solid rgba(148, 163, 184, 0.2)",
            paddingTop: "24px",
            fontSize: "20px",
            color: "#94a3b8",
          }}
        >
          <span>pip install mcp-win-stdio</span>
          <span>mcp-win-stdio.vercel.app</span>
        </div>
      </div>
    ),
    { ...size }
  );
}
