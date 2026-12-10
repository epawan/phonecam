#!/usr/bin/env bash
# Runs INSIDE a fedora container.  usage: build-rpm.sh VERSION TAG TARBALL SERVER_JAR OUT_DIR
set -euo pipefail
VER="${1:?}"; TAG="${2:?}"; TARBALL="$(readlink -f "${3:?}")"; JAR="$(readlink -f "${4:?}")"; OUT="${5:?}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
rpmver="${VER//-/\~}"            # 0.2.0-rc.1 -> 0.2.0~rc.1
dnf -y install rpm-build >/dev/null
top="$(mktemp -d)"; mkdir -p "$top"/{SOURCES,SPECS,BUILD,RPMS,SRPMS} "$OUT"
cp "$TARBALL" "$top/SOURCES/phonecam-${TAG}-linux.tar.gz"
cp "$JAR" "$top/SOURCES/scrcpy-server"
cp "$HERE/phonecam.spec" "$top/SPECS/"
rpmbuild -bb --define "_topdir $top" --define "pc_version $rpmver" --define "pc_tag $TAG" "$top/SPECS/phonecam.spec"
cp "$top"/RPMS/noarch/*.rpm "$OUT/"
