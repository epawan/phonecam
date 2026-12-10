#!/usr/bin/env bash
# Add .deb files to an APT repo tree and (re)generate + sign its indexes.  Old versions are kept.
# usage: build-apt.sh SITE_DIR DEB_DIR GPG_KEY_ID      (GNUPGHOME must hold the signing key; optional GPG_PASSPHRASE_FILE)
set -euo pipefail
SITE="${1:?site dir}"; DEBS="${2:?deb dir}"; KEY="${3:?key id}"
mkdir -p "$SITE"; SITE="$(cd "$SITE" && pwd)"
POOL="$SITE/apt/pool/main/p/phonecam"; DIST="$SITE/apt/dists/stable"
mkdir -p "$POOL" "$DIST/main/binary-all"
cp "$DEBS"/*.deb "$POOL/"
cd "$SITE/apt"
apt-ftparchive packages pool > dists/stable/main/binary-all/Packages
gzip -9kf dists/stable/main/binary-all/Packages
cat > "$DIST/apt-ftparchive.conf" <<'EOT'
APT::FTPArchive::Release {
  Origin "PhoneCam";
  Label "PhoneCam";
  Suite "stable";
  Codename "stable";
  Architectures "all";
  Components "main";
  Description "PhoneCam package repository";
};
EOT
apt-ftparchive -c "$DIST/apt-ftparchive.conf" release "$DIST" > "$DIST/Release.new"
mv "$DIST/Release.new" "$DIST/Release"
rm -f "$DIST/apt-ftparchive.conf" "$DIST/InRelease" "$DIST/Release.gpg"
GPGARGS=(--batch --yes --local-user "$KEY")
[ -n "${GPG_PASSPHRASE_FILE:-}" ] && GPGARGS+=(--pinentry-mode loopback --passphrase-file "$GPG_PASSPHRASE_FILE")
gpg "${GPGARGS[@]}" --clearsign -o "$DIST/InRelease" "$DIST/Release"
gpg "${GPGARGS[@]}" --armor --detach-sign -o "$DIST/Release.gpg" "$DIST/Release"
