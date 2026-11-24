#!/usr/bin/env bash
# PhoneCam installer: scrcpy (no sudo), v4l2loopback config (sudo), app + menu entry.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VER="v5.0.1"
BASE="https://github.com/Genymobile/scrcpy/releases/download/${VER}"
ARCHIVE="scrcpy-linux-x86_64-${VER}.tar.gz"

echo "==> 1/4 Installing scrcpy ${VER} into ~/.local"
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

echo "==> 2/4 Setting up the virtual cameras on every boot (sudo)"
# /dev/video10 = "Phone Camera" (what Meet/Zoom use)
# /dev/video11 = internal: scrcpy writes here, PhoneCam relays it to video10 + the preview
sudo tee /etc/modules-load.d/phonecam.conf >/dev/null <<'EOF'
v4l2loopback
EOF
sudo tee /etc/modprobe.d/phonecam.conf >/dev/null <<'EOF'
options v4l2loopback devices=2 video_nr=10,11 card_label="Phone Camera","PhoneCam internal (do not select)" exclusive_caps=1,1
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
    echo "    Until then PhoneCam works as before, just without the live preview."
  fi
fi

echo "==> 3/4 Installing the phonecam command"
mkdir -p "$HOME/.local/bin"
install -m 755 "$HERE/phonecam" "$HOME/.local/bin/phonecam"
install -m 755 "$HERE/phonecam-gui" "$HOME/.local/bin/phonecam-gui"

echo "==> 4/4 Adding PhoneCam to the app menu"
mkdir -p "$HOME/.local/share/applications"
install -m 644 "$HERE/phonecam.desktop" "$HOME/.local/share/applications/phonecam.desktop"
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
