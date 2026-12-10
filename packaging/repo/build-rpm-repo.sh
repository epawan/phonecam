#!/usr/bin/env bash
# Add .rpm files to a DNF repo tree, sign the packages and repomd.xml.  Old versions are kept.
# usage: build-rpm-repo.sh SITE_DIR RPM_DIR GPG_KEY_ID      (optional GPG_PASSPHRASE_FILE)
set -euo pipefail
SITE="${1:?site dir}"; RPMS="${2:?rpm dir}"; KEY="${3:?key id}"
R="$SITE/rpm"; mkdir -p "$R"
cp "$RPMS"/*.rpm "$R/"
GPGCMD="gpg --batch --yes --pinentry-mode loopback --no-armor"
[ -n "${GPG_PASSPHRASE_FILE:-}" ] && GPGCMD="$GPGCMD --passphrase-file $GPG_PASSPHRASE_FILE"
for f in "$R"/*.rpm; do
  rpmsign --define "_gpg_name $KEY" --define "__gpg_sign_cmd %{__gpg} $GPGCMD --no-verbose --no-secmem-warning -u \"%{_gpg_name}\" -sbo %{__signature_filename} --digest-algo sha256 %{__plaintext_filename}" --addsign "$f"
done
createrepo_c --update "$R"
rm -f "$R/repodata/repomd.xml.asc"
GPGARGS=(--batch --yes --local-user "$KEY" --armor --detach-sign)
[ -n "${GPG_PASSPHRASE_FILE:-}" ] && GPGARGS+=(--pinentry-mode loopback --passphrase-file "$GPG_PASSPHRASE_FILE")
gpg "${GPGARGS[@]}" -o "$R/repodata/repomd.xml.asc" "$R/repodata/repomd.xml"
