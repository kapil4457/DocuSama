import type { MetadataRoute } from "next";

/** Authenticated app surfaces should never be indexed. */
export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      disallow: [
        "/admin",
        "/chat",
        "/change-password",
        "/doc-guide",
        "/global-documents",
        "/login",
        "/manage-organizations",
        "/my-organization",
        "/profile",
        "/settings",
        "/workspace",
        "/workspaces",
      ],
    },
  };
}
