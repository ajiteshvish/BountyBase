import path from "path";
import type { NextConfig } from "next";

const PRODUCTION_API_BASE_URL = "https://bountybase-nvqo.onrender.com";

function getApiBaseUrl() {
  const configuredBaseUrl =
    process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_BASE_URL;

  if (configuredBaseUrl) {
    return configuredBaseUrl.replace(/\/+$/, "");
  }

  return process.env.NODE_ENV === "production"
    ? PRODUCTION_API_BASE_URL
    : "http://127.0.0.1:8000";
}

const apiBaseUrl = getApiBaseUrl();
const distDir = process.env.NEXT_DIST_DIR || ".next";

const nextConfig: NextConfig = {
  distDir,
  serverExternalPackages: [
    "@grpc/grpc-js",
    "@grpc/proto-loader",
    "protobufjs",
    "long",
  ],
  turbopack: {
    root: path.resolve(__dirname),
    resolveAlias: {
      algosdk: "algosdk/dist/cjs/index.js",
    },
  },
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: `${apiBaseUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
