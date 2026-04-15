import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const args = process.argv.slice(2);
const command = args[0] ?? "";
const useTurbo = args.includes("--turbopack") || args.includes("--turbo");

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..");
const nextBin = path.join(projectRoot, "node_modules", "next", "dist", "bin", "next");

const preferredNodeBin = "/opt/homebrew/opt/node@20/bin/node";
const nodeBin =
  process.env.NODE_BIN ||
  (process.platform === "darwin" && fs.existsSync(preferredNodeBin)
    ? preferredNodeBin
    : process.execPath);

const env = { ...process.env };

if (command === "dev") {
  env.NEXT_DIST_DIR = useTurbo ? ".next-turbo" : ".next";

  if (useTurbo) {
    fs.rmSync(path.join(projectRoot, env.NEXT_DIST_DIR), {
      force: true,
      recursive: true,
    });
    fs.mkdirSync(path.join(projectRoot, env.NEXT_DIST_DIR), { recursive: true });
  } else {
    fs.rmSync(path.join(projectRoot, env.NEXT_DIST_DIR, "dev"), {
      force: true,
      recursive: true,
    });
    fs.mkdirSync(path.join(projectRoot, env.NEXT_DIST_DIR), { recursive: true });
  }
}

const result = spawnSync(nodeBin, [nextBin, ...args], {
  cwd: projectRoot,
  env,
  stdio: "inherit",
});

if (result.error) {
  throw result.error;
}

process.exit(result.status ?? 1);
