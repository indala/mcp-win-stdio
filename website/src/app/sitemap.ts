import type { MetadataRoute } from "next";
import { CLI_COMMANDS } from "@/data/cli";
import { ALL_SERVERS } from "@/data/servers";
import { SITE_INFO } from "@/data/mws";

export default function sitemap(): MetadataRoute.Sitemap {
  const base = SITE_INFO.url;
  const staticRoutes = [
    "",
    "/docs",
    "/docs/getting-started",
    "/docs/demos",
    "/docs/cli",
    "/docs/servers",
    "/docs/architecture",
    "/docs/security",
  ].map((route) => ({
    url: `${base}${route}`,
    changeFrequency: "weekly" as const,
    priority: route === "" ? 1 : route === "/docs" ? 0.9 : 0.8,
  }));

  const cliRoutes = CLI_COMMANDS.map((cmd) => ({
    url: `${base}/docs/cli/${cmd.slug}`,
    changeFrequency: "monthly" as const,
    priority: 0.7,
  }));

  const serverRoutes = ALL_SERVERS.map((srv) => ({
    url: `${base}/docs/servers/${srv.slug}`,
    changeFrequency: "weekly" as const,
    priority: 0.85,
  }));

  return [...staticRoutes, ...cliRoutes, ...serverRoutes];
}
