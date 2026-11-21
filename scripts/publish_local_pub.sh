#!/usr/bin/env bash
# publish_local_pub.sh — publish the kylin_ocr package to a hosted pub source.
#
# Implements the "publish" step of the binary distribution chain
# (docs/binary-distribution.md): consumers (e.g. SanCask) pull the published
# `kylin_ocr` package from a hosted source — they never reference KylinOCR
# source via path:/git:.
#
# Usage:
#   ./scripts/publish_local_pub.sh                # use PUB_HOSTED_URL or localhost:9920
#   PUB_HOSTED_URL=http://localhost:9920 ./scripts/publish_local_pub.sh
#
# The hosted source can be:
#   - an in-network private pub registry (recommended for real consumption), or
#   - a local pub_server on :9920 (dev-only).
#
# NOTE on pub_server: the reference `pub_server` package predates Dart null
# safety, so `dart pub global activate pub_server` may fail on modern SDKs.
# Prefer a null-safe registry (e.g. repub) or an existing private registry;
# this script only needs a reachable hosted source + PUB_HOSTED_URL.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DART_PKG="$REPO_ROOT/wrappers/dart"

# Resolve the hosted URL: env > flag default > localhost:9920.
HOSTED_URL="${PUB_HOSTED_URL:-http://localhost:9920}"

echo "[pub] repo root:    $REPO_ROOT"
echo "[pub] dart package: $DART_PKG"
echo "[pub] hosted url:   $HOSTED_URL"

# 1) Validate the package first (never publish a broken archive).
echo "[pub] Validating package (dart pub publish --dry-run)"
(
  cd "$DART_PKG"
  dart pub publish --dry-run
)

# 2) Publish to the hosted source.
echo "[pub] Publishing to $HOSTED_URL"
PUB_HOSTED_URL="$HOSTED_URL" dart pub publish --force --directory "$DART_PKG"

echo "[pub] Done. kylin_ocr published to $HOSTED_URL"
echo "[pub] Consumers resolve via:"
echo "      export PUB_HOSTED_URL=$HOSTED_URL   # on the consuming host"
