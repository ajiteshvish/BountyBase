import path from "path";
import type { NextConfig } from "next";

const PRODUCTION_API_BASE_URL = "https://bountybase-fpd5.onrender.com";

function normalizeApiBaseUrl(rawValue: string) {
  const candidates = rawValue
    .split(",")
    .map((value) => value.trim().replace(/\/+$/, ""))
    .filter(Boolean);

  if (!candidates.length) {
    return null;
  }

  if (process.env.NODE_ENV === "production") {
    return (
      candidates.find((value) => value.startsWith("https://")) ||
      candidates.find((value) => !value.includes("127.0.0.1") && !value.includes("localhost")) ||
      candidates[0]
    );
  }

  return candidates[0];
}

function getApiBaseUrl() {
  const configuredBaseUrl =
    process.env.API_BASE_URL || process.env.NEXT_PUBLIC_API_BASE_URL;

  if (configuredBaseUrl) {
    const normalized = normalizeApiBaseUrl(configuredBaseUrl);
    if (normalized) {
      return normalized;
    }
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
