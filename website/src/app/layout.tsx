import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono, Space_Grotesk, Geist } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/AppShell";
import { MotionProvider, ScrollProgressBar } from "@/components/MotionPrimitives";
import { SITE_INFO } from "@/data/mws";
import { cn } from "@/lib/utils";

const geist = Geist({subsets:['latin'],variable:'--font-sans'});

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const spaceGrotesk = Space_Grotesk({
  subsets: ["latin"],
  variable: "--font-space-grotesk",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#fafbfd" },
    { media: "(prefers-color-scheme: dark)", color: "#060a13" },
  ],
};

export const metadata: Metadata = {
  metadataBase: new URL(SITE_INFO.url),
  title: {
    default: `${SITE_INFO.name} — Developer Workspace Infrastructure for AI Agents`,
    template: `%s | ${SITE_INFO.name}`,
  },
  description: SITE_INFO.description,
  alternates: {
    canonical: "/",
  },
  keywords: [
    "mcp",
    "mcp-win-stdio",
    "mws",
    "Model Context Protocol",
    "Windows",
    "MCP gateway",
    "AI developer workspace",
    "Claude",
    "Cursor",
    "Gemini",
    "ChatGPT",
    "Windsurf",
    "GitHub Copilot",
  ],
  openGraph: {
    title: `${SITE_INFO.name} — Developer Workspace Infrastructure for AI Agents`,
    description: SITE_INFO.description,
    type: "website",
    url: SITE_INFO.url,
    locale: "en_US",
    siteName: SITE_INFO.name,
  },
  twitter: {
    card: "summary",
    title: `${SITE_INFO.name} — Developer Workspace Infrastructure for AI Agents`,
    description: SITE_INFO.description,
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      data-theme="light"
      data-scroll-behavior="smooth"
      suppressHydrationWarning
      className={cn(inter.variable, spaceGrotesk.variable, jetbrainsMono.variable, "font-sans", geist.variable)}
    >
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{var t=localStorage.getItem("mws-theme");var v=(t==="dark"||t==="light")?t:"light";document.documentElement.setAttribute("data-theme",v);document.documentElement.classList.toggle("dark",v==="dark");document.documentElement.style.colorScheme=v;}catch(e){}})();`,
          }}
        />
      </head>
      <body className="selection-theme min-h-screen antialiased">
        <MotionProvider>
          <a
            href="#main-content"
            className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[120] focus:rounded-lg focus:bg-sky-600 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white"
          >
            Skip to content
          </a>
          <ScrollProgressBar />
          <AppShell>{children}</AppShell>
        </MotionProvider>
      </body>
    </html>
  );
}
