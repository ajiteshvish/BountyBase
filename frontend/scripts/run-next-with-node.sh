#!/usr/bin/env bash
set -euo pipefail

NODE_BIN="${NODE_BIN:-}"
COMMAND="${1:-}"
USE_TURBO=false

if [ -z "$NODE_BIN" ]; then
  if [ -x /opt/homebrew/opt/node@20/bin/node ]; then
    NODE_BIN=/opt/homebrew/opt/node@20/bin/node
  else
    NODE_BIN="$(command -v node)"
  fi
fi

for arg in "$@"; do
  if [ "$arg" = "--turbopack" ] || [ "$arg" = "--turbo" ]; then
    USE_TURBO=true
    break
  fi
done

if [ "$COMMAND" = "dev" ]; then
  if [ "$USE_TURBO" = true ]; then
    export NEXT_DIST_DIR=".next-turbo"
    rm -rf "$NEXT_DIST_DIR"
    mkdir -p "$NEXT_DIST_DIR"
  else
    export NEXT_DIST_DIR=".next"
    rm -rf "$NEXT_DIST_DIR/dev"
    mkdir -p "$NEXT_DIST_DIR"
  fi
fi

exec "$NODE_BIN" ./node_modules/next/dist/bin/next "$@"
