import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { Navbar } from "@/components/Navbar";
import { Footer } from "@/components/Footer";
import { SITE_INFO } from "@/data/mws";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: {
    default: `${SITE_INFO.name} — Unified MCP Gateway for Windows AI Clients`,
    template: `%s | ${SITE_INFO.name}`,
  },
  description: SITE_INFO.description,
  keywords: [
    "mcp",
    "mcp-win-stdio",
    "mws",
    "Model Context Protocol",
    "Windows",
    "MCP gateway",
    "Claude",
    "Cursor",
    "Gemini",
    "ChatGPT",
    "Windsurf",
    "GitHub Copilot",
  ],
  openGraph: {
    title: `${SITE_INFO.name} — Unified MCP Gateway`,
    description: SITE_INFO.description,
    type: "website",
    siteName: SITE_INFO.name,
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="min-h-screen antialiased selection:bg-sky-500/30 selection:text-sky-200">
        <Navbar />
        <main>{children}</main>
        <Footer />
      </body>
    </html>
  );
}
