import catalog from "@/data/generated/tools-catalog.json";

export interface ServerToolCounts {
  version: string;
  totalServers: number;
  totalTools: number;
  bySlug: Record<string, number>;
}

/**
 * Canonical tool counts derived from generated/tools-catalog.json (single source of truth).
 */
export function getServerToolCounts(): ServerToolCounts {
  const bySlug: Record<string, number> = {};
  for (const srv of catalog.servers) {
    bySlug[srv.slug] = srv.declaredTools;
  }
  return {
    version: catalog.version,
    totalServers: catalog.totalServers,
    totalTools: catalog.totalDeclaredTools,
    bySlug,
  };
}
