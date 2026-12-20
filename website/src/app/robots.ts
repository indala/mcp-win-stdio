import type { MetadataRoute } from "next";
import { SITE_INFO } from "@/data/mws";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
    },
    sitemap: `${SITE_INFO.url}/sitemap.xml`,
  };
}
