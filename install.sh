#!/usr/bin/env bash
# PhoneCam installer: scrcpy-server (no sudo), system packages + v4l2loopback config (sudo), app + menu entry.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VER="v5.0.1"
BASE="https://github.com/Genymobile/scrcpy/releases/download/${VER}"
ARCHIVE="scrcpy-linux-x86_64-${VER}.tar.gz"

echo "==> 1/5 Installing scrcpy ${VER} into ~/.local"
if [ -x "$HOME/.local/bin/scrcpy" ] && "$HOME/.local/bin/scrcpy" --version 2>/dev/null | grep -q "${VER#v}"; then
  echo "    already installed"
else
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  ( cd "$WORK"
    curl -fL -o "$ARCHIVE" "${BASE}/${ARCHIVE}"
    curl -fL -o SHA256SUMS.txt "${BASE}/SHA256SUMS.txt"
    grep " ${ARCHIVE}\$" SHA256SUMS.txt | sha256sum -c -
    mkdir -p "$HOME/.local/share/scrcpy" "$HOME/.local/bin"
    tar -xzf "$ARCHIVE" -C "$HOME/.local/share/scrcpy" --strip-components=1
  )
  ln -sf "$HOME/.local/share/scrcpy/scrcpy" "$HOME/.local/bin/scrcpy"
fi

echo "==> 2/5 Checking system packages (GStreamer + PyGObject)"
PKGS="python3-gi gir1.2-gst-plugins-base-1.0 gstreamer1.0-libav gstreamer1.0-plugins-good gstreamer1.0-plugins-base gstreamer1.0-plugins-bad v4l2loopback-utils"
MISSING=""
for p in $PKGS; do dpkg -s "$p" >/dev/null 2>&1 || MISSING="$MISSING $p"; done
if [ -n "$MISSING" ]; then
  echo "    installing:$MISSING (sudo)"
  sudo apt-get install -y $MISSING
else
  echo "    all present"
fi

echo "==> 3/5 Setting up the virtual cameras on every boot (sudo)"
# /dev/video10 = "Phone Camera" (what Meet/Zoom use)
# /dev/video11 = internal: only used by `phonecam start --source legacy` (scrcpy client fallback) and tests
sudo tee /etc/modules-load.d/phonecam.conf >/dev/null <<'EOF'
v4l2loopback
EOF
sudo tee /etc/modprobe.d/phonecam.conf >/dev/null <<'EOF'
options v4l2loopback devices=2 video_nr=10,11 card_label="Phone Camera,PhoneCam internal (do not select)" exclusive_caps=1,1
EOF
if ! lsmod | grep -q '^v4l2loopback'; then
  sudo modprobe v4l2loopback
elif [ ! -e /dev/video11 ]; then
  echo "    Reloading the virtual camera driver to add the internal device…"
  "$HOME/.local/bin/phonecam" stop >/dev/null 2>&1 || true
  if sudo modprobe -r v4l2loopback 2>/dev/null; then
    sudo modprobe v4l2loopback
  else
    echo "    !! The camera is in use (close Meet/Zoom/browser tabs using it), then run:"
    echo "       sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback"
    echo "    Until then only the legacy source needs it; the default source works without it."
  fi
fi

# Members of group video can repair the cameras without a password (phonecam repair, via /dev/v4l2loopback).
if ! id -nG "$USER" | tr ' ' '\n' | grep -qx video; then
  echo "    adding $USER to group video (takes effect after logging out and back in)"
  sudo usermod -aG video "$USER"
fi

echo "==> 4/5 Installing the phonecam command"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/phonecam"
rm -rf "$HOME/.local/share/phonecam/phonecam_core"
cp -r "$HERE/phonecam_core" "$HOME/.local/share/phonecam/phonecam_core"
find "$HOME/.local/share/phonecam/phonecam_core" -name __pycache__ -type d -prune -exec rm -rf {} +
install -m 755 "$HERE/phonecam" "$HOME/.local/bin/phonecam"
install -m 755 "$HERE/phonecam-gui" "$HOME/.local/bin/phonecam-gui"

echo "==> 5/5 Adding PhoneCam to the app menu"
mkdir -p "$HOME/.local/share/applications"
install -m 644 "$HERE/phonecam.desktop" "$HOME/.local/share/applications/phonecam.desktop"
mkdir -p "$HOME/.local/share/icons/hicolor/scalable/apps"
install -m 644 "$HERE/assets/phonecam.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/phonecam.svg"
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

APK="$HERE/android/build/PhoneCamRemote.apk"
SERIAL="$(adb devices 2>/dev/null | awk 'NR>1 && $2=="device" {print $1; exit}')"
if [ -f "$APK" ] && [ -n "$SERIAL" ]; then
  echo "==> Installing the PhoneCam Remote app on the phone"
  adb -s "$SERIAL" install -r "$APK" || echo "    (skipped: install it later with: adb install -r $APK)"
fi

echo
echo "Done. Open 'PhoneCam' from the app menu, or run: phonecam start"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
  echo "Note: add ~/.local/bin to your PATH (log out and back in usually does it)." ;;
esac
