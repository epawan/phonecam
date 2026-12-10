#!/usr/bin/env bash
# Write GitHub release notes for a tag: highlights from CHANGELOG.md, a downloads table with
# direct links to every asset, and install steps that match what the release actually offers.
#   usage: release-notes.sh TAG DIST_DIR [OWNER/REPO]  > notes.md
set -euo pipefail

TAG="$1"; DIST="$2"; REPO="${3:-epawan/phonecam}"
V="${TAG#v}"; BASE="${V%%-*}"                        # 0.2.0-rc.1 -> 0.2.0
DL="https://github.com/${REPO}/releases/download/${TAG}"
PAGES="https://epawan.github.io/phonecam"
PRE=0; [[ "$V" == *-* ]] && PRE=1

asset() { (cd "$DIST" && ls $1 2>/dev/null | head -1) || true; }
size()  { local b; b=$(stat -c %s "$DIST/$1"); if [ "$b" -ge 1048576 ]; then echo "$((b / 1048576)) MB"; else echo "$(( (b + 1023) / 1024 )) KB"; fi; }
row()   { local f; f=$(asset "$2"); [ -n "$f" ] && echo "| $1 | [\`$f\`](${DL}/${f}) | $(size "$f") |"; return 0; }

# Highlights: the tag's own CHANGELOG section, else its base version, else Unreleased.
notes=""
if [ -f CHANGELOG.md ]; then
  for want in "$V" "$BASE" "Unreleased"; do
    notes=$(awk -v v="$want" '
      /^## \[/ { if (found) exit; if (index($0, "[" v "]")) { found=1; next } }
      found' CHANGELOG.md)
    [ -n "$(echo "$notes" | tr -d '[:space:]')" ] && break
  done
fi

if [ "$PRE" = 1 ]; then
  echo "> **Pre-release for testing.** The APT/DNF repositories, AUR package and winget package"
  echo "> are published with the stable ${BASE} release. Report problems in"
  echo "> [Issues](https://github.com/${REPO}/issues)."
  echo
fi

echo "## Downloads"
echo
echo "| Platform | File | Size |"
echo "| --- | --- | --- |"
row "Android remote (APK)"      'PhoneCamRemote-*.apk'
row "Windows 10/11 (x64)"       'PhoneCam-*-windows-x64.zip'
row "Debian / Ubuntu"           '*.deb'
row "Fedora"                    '*.rpm'
row "Linux (any, source)"       'phonecam-*-linux.tar.gz'
row "Windows (source)"          'phonecam-*-windows.zip'
echo
echo "Checksums: [\`SHA256SUMS-packages.txt\`](${DL}/SHA256SUMS-packages.txt) ·"
echo "[\`SHA256SUMS-desktop.txt\`](${DL}/SHA256SUMS-desktop.txt)"
if ls "$DIST"/*-debugsigned.apk >/dev/null 2>&1; then
  echo
  echo "> **Note:** the APK in this release is signed with a debug key."
fi

echo
echo "## Install"
echo
deb=$(asset '*.deb'); rpm=$(asset '*.rpm')
echo "**Debian / Ubuntu**"
echo '```sh'
[ -n "$deb" ] && echo "curl -LO ${DL}/${deb} && sudo apt install ./${deb}"
echo '```'
echo "**Fedora** (enable [RPM Fusion](https://rpmfusion.org/Configuration) first)"
echo '```sh'
[ -n "$rpm" ] && echo "sudo dnf install ${DL}/${rpm}"
echo '```'
echo "**Windows:** install [OBS Studio](https://obsproject.com/) 30+, start its Virtual Camera once,"
echo "close OBS, then extract the Windows zip and run \`PhoneCam.exe\`."
echo
echo "**Android remote:** \`adb install -r PhoneCamRemote-${TAG}.apk\` with the phone connected."
if [ "$PRE" = 0 ]; then
  echo
  echo "**Package repositories:** \`apt\` and \`dnf\` repositories at ${PAGES}/ ·"
  echo "Arch: \`yay -S phonecam\` · Windows: \`winget install epawan.PhoneCam\` (after manifest acceptance)."
fi

if [ -n "$(echo "$notes" | tr -d '[:space:]')" ]; then
  echo
  echo "## What's new"
  echo "$notes" | sed 's/^### /#### /'
fi
