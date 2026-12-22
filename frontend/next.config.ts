import type { NextConfig } from "next";

// The browser only ever calls same-origin /api/*; Next proxies it to FastAPI.
// Rewrites are resolved at build time, so container builds pass API_BASE_URL as a build arg.
const apiBaseUrl = process.env.API_BASE_URL ?? "http://127.0.0.1:8101";

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${apiBaseUrl}/api/:path*` },
      { source: "/backend/readyz", destination: `${apiBaseUrl}/readyz` },
    ];
  },
};

export default nextConfig;
