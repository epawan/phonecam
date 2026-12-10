#!/usr/bin/env bash
# Lay out the Linux package payload.  Shared by .deb, .rpm and the Arch PKGBUILD.
# usage: stage-linux.sh SRC_DIR DEST_DIR SERVER_JAR [PREFIX=/usr]
#   SRC_DIR  = repo checkout or the extracted release tarball
set -euo pipefail
SRC="$(cd "${1:?src}" && pwd)"; DEST="${2:?dest}"; JAR="${3:?jar}"; P="${4:-/usr}"
LIB="$DEST$P/lib/phonecam"
install -d "$LIB" "$DEST$P/bin" "$DEST$P/share/applications" "$DEST$P/share/icons/hicolor/scalable/apps" \
           "$DEST$P/share/phonecam" "$DEST/etc/modprobe.d" "$DEST/etc/modules-load.d" "$DEST$P/share/doc/phonecam"
cp -r "$SRC/phonecam_core" "$LIB/phonecam_core"
find "$LIB/phonecam_core" -name __pycache__ -type d -prune -exec rm -rf {} +
install -m 755 "$SRC/phonecam" "$LIB/phonecam"
install -m 755 "$SRC/phonecam-gui" "$LIB/phonecam-gui"
for c in phonecam phonecam-gui; do
  printf '#!/bin/sh\nexec /usr/bin/python3 %s/lib/phonecam/%s "$@"\n' "$P" "$c" > "$DEST$P/bin/$c"
  chmod 755 "$DEST$P/bin/$c"
done
install -m 644 "$SRC/phonecam.desktop" "$DEST$P/share/applications/phonecam.desktop"
install -m 644 "$SRC/assets/phonecam.svg" "$DEST$P/share/icons/hicolor/scalable/apps/phonecam.svg"
install -m 644 "$JAR" "$DEST$P/share/phonecam/scrcpy-server"
install -m 644 "$SRC/LICENSE" "$DEST$P/share/doc/phonecam/LICENSE"
[ -f "$SRC/THIRD_PARTY_NOTICES.md" ] && install -m 644 "$SRC/THIRD_PARTY_NOTICES.md" "$DEST$P/share/doc/phonecam/THIRD_PARTY_NOTICES.md"
[ -f "$SRC/README.md" ] && install -m 644 "$SRC/README.md" "$DEST$P/share/doc/phonecam/README.md"
printf 'v4l2loopback\n' > "$DEST/etc/modules-load.d/phonecam.conf"
# /dev/video10 = "Phone Camera" (Meet/Zoom); /dev/video11 = internal (legacy source and tests)
printf 'options v4l2loopback devices=2 video_nr=10,11 card_label="Phone Camera,PhoneCam internal (do not select)" exclusive_caps=1,1\n' \
  > "$DEST/etc/modprobe.d/phonecam.conf"
chmod 644 "$DEST/etc/modprobe.d/phonecam.conf" "$DEST/etc/modules-load.d/phonecam.conf"
chmod -R u+rwX,go+rX,go-w "$DEST"
