#!/usr/bin/env bash
# Minimal `makepkg --printsrcinfo` for this PKGBUILD (so CI needs no Arch container).
set -euo pipefail
source "${1:?PKGBUILD}"
echo "pkgbase = $pkgname"
echo "	pkgdesc = $pkgdesc"
echo "	pkgver = $pkgver"
echo "	pkgrel = $pkgrel"
echo "	url = $url"
echo "	install = $install"
for a in "${arch[@]}"; do echo "	arch = $a"; done
for l in "${license[@]}"; do echo "	license = $l"; done
for d in "${depends[@]}"; do echo "	depends = $d"; done
for d in "${optdepends[@]}"; do echo "	optdepends = $d"; done
for s in "${source[@]}"; do echo "	source = $s"; done
for s in "${sha256sums[@]}"; do echo "	sha256sums = $s"; done
echo
echo "pkgname = $pkgname"
