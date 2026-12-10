#!/usr/bin/env bash
# usage: build-deb.sh VERSION SRC_DIR OUT_DIR      (VERSION like 0.2.0 or 0.2.0-rc.1)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../versions.env"
VER="${1:?version}"; SRC="${2:?src dir}"; OUT="${3:?out dir}"
T="~"; DEBVER="${VER/-/$T}"                      # 0.2.0-rc.1 -> 0.2.0~rc.1 (sorts before 0.2.0)
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$OUT"
"$HERE/../fetch-server.sh" "$W/scrcpy-server"
R="$W/root"
"$HERE/../stage-linux.sh" "$SRC" "$R" "$W/scrcpy-server" /usr
install -d "$R/DEBIAN"
SIZE=$(du -sk "$R" | cut -f1)
cat > "$R/DEBIAN/control" <<EOT
Package: phonecam
Version: $DEBVER
Architecture: all
Maintainer: PhoneCam maintainers <noreply@users.noreply.github.com>
Installed-Size: $SIZE
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-libav, adb, v4l2loopback-dkms | v4l2loopback-modules
Recommends: libnotify-bin, v4l2loopback-utils
Section: video
Priority: optional
Homepage: https://github.com/epawan/phonecam
Description: Use an Android phone as a webcam
 PhoneCam streams the phone camera over USB (or Wi-Fi, with automatic failover)
 into a v4l2loopback virtual camera that Meet, Zoom and other apps can use.
 Includes the daemon, a GTK4 window and the pinned scrcpy-server ${SCRCPY_VERSION}.
EOT
printf '/etc/modprobe.d/phonecam.conf\n/etc/modules-load.d/phonecam.conf\n' > "$R/DEBIAN/conffiles"
cat > "$R/DEBIAN/postinst" <<'EOT'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
  # Load the virtual cameras now when the module exists; never fail the install if it does not.
  if modinfo v4l2loopback >/dev/null 2>&1 && ! lsmod | grep -q '^v4l2loopback'; then
    modprobe v4l2loopback >/dev/null 2>&1 || echo "phonecam: could not load v4l2loopback now; it will load on next boot." >&2
  elif [ ! -e /dev/video11 ] && lsmod | grep -q '^v4l2loopback'; then
    echo "phonecam: v4l2loopback is already loaded with other settings; reboot (or: sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback) to get /dev/video10 and /dev/video11." >&2
  fi
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor 2>/dev/null || true
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications 2>/dev/null || true
fi
exit 0
EOT
cat > "$R/DEBIAN/postrm" <<'EOT'
#!/bin/sh
set -e
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor 2>/dev/null || true
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications 2>/dev/null || true
exit 0
EOT
chmod 755 "$R/DEBIAN/postinst" "$R/DEBIAN/postrm"
find "$R" -type d -exec chmod 755 {} +
dpkg-deb --root-owner-group --build "$R" "$OUT/phonecam_${DEBVER}_all.deb"
