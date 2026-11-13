/** @type {import('next').NextConfig} */
const apiInternalUrl = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";

const nextConfig = {
  reactStrictMode: true,
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    // В dev Caddy не нужен: Next проксирует API и собранные бандлы.
    // В production те же пути обслуживает Caddy.
    return [
      {
        source: "/api/:path*",
        destination: `${apiInternalUrl}/api/:path*`,
      },
      {
        source: "/module-assets/:path*",
        destination: `${apiInternalUrl}/module-assets/:path*`,
      },
    ];
  },
};

export default nextConfig;