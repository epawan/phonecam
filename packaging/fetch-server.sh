#!/usr/bin/env bash
# Fetch scrcpy-server (pinned) and verify it against the official SHA256SUMS.txt.
# usage: fetch-server.sh OUTFILE      (honours PHONECAM_SERVER_JAR to use a local jar, for offline builds)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/versions.env"
OUT="${1:?usage: fetch-server.sh OUTFILE}"
if [ -n "${PHONECAM_SERVER_JAR:-}" ]; then cp "$PHONECAM_SERVER_JAR" "$OUT"; echo "using local jar $PHONECAM_SERVER_JAR"; exit 0; fi
V="v${SCRCPY_VERSION}"
BASE="https://github.com/Genymobile/scrcpy/releases/download/${V}"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
curl -fsSL -o "$W/SHA256SUMS.txt" "$BASE/SHA256SUMS.txt"
ASSET="scrcpy-server-${V}"
curl -fsSL -o "$W/$ASSET" "$BASE/$ASSET"
( cd "$W" && grep " ${ASSET}\$" SHA256SUMS.txt | sha256sum -c - )
install -m 644 "$W/$ASSET" "$OUT"
