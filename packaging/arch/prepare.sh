#!/usr/bin/env bash
# usage: prepare.sh VERSION TARBALL SERVER_JAR OUT_DIR  -> OUT_DIR/{PKGBUILD,phonecam.install,.SRCINFO}
set -euo pipefail
VER="${1:?}"; TARBALL="${2:?}"; JAR="${3:?}"; OUT="${4:?}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$OUT"
cp "$HERE/phonecam.install" "$OUT/"
s1=$(sha256sum "$TARBALL" | cut -d' ' -f1); s2=$(sha256sum "$JAR" | cut -d' ' -f1)
sed -e "s/^pkgver=.*/pkgver=${VER//-/_}/" -e "s/^pkgrel=.*/pkgrel=1/" \
    -e "s/^sha256sums=.*/sha256sums=('$s1' '$s2')/" "$HERE/PKGBUILD" > "$OUT/PKGBUILD"
bash "$HERE/gen-srcinfo.sh" "$OUT/PKGBUILD" > "$OUT/.SRCINFO"
