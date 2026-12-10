#!/usr/bin/env python3
"""Generate the three winget manifests for epawan.PhoneCam.  usage: generate.py VERSION ZIP OUT_DIR
The zip is PhoneCam-<version>-windows-x64.zip; the SHA256 is computed from it.  Not auto-submitted."""
import hashlib
import sys
from datetime import date
from pathlib import Path

ver, zip_path, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
sha = hashlib.sha256(zip_path.read_bytes()).hexdigest().upper()
url = f"https://github.com/epawan/phonecam/releases/download/v{ver}/{zip_path.name}"
ident = "epawan.PhoneCam"
schema = "https://aka.ms/winget-manifest.{}.1.6.0.schema.json"
out.mkdir(parents=True, exist_ok=True)
head = lambda kind: f"# yaml-language-server: $schema={schema.format(kind)}\n\nPackageIdentifier: {ident}\nPackageVersion: {ver}\n"
(out / f"{ident}.yaml").write_text(head("version") + "DefaultLocale: en-US\nManifestType: version\nManifestVersion: 1.6.0\n")
(out / f"{ident}.installer.yaml").write_text(head("installer") + f"""InstallerType: zip
NestedInstallerType: portable
NestedInstallerFiles:
- RelativeFilePath: PhoneCam\\phonecam-cli.exe
  PortableCommandAlias: phonecam
Commands:
- phonecam
UpgradeBehavior: install
ReleaseDate: {date.today().isoformat()}
Dependencies:
  PackageDependencies:
  - PackageIdentifier: OBSProject.OBSStudio
Installers:
- Architecture: x64
  InstallerUrl: {url}
  InstallerSha256: {sha}
ManifestType: installer
ManifestVersion: 1.6.0
""")
(out / f"{ident}.locale.en-US.yaml").write_text(head("defaultLocale") + f"""PackageLocale: en-US
Publisher: PhoneCam contributors
PublisherUrl: https://github.com/epawan/phonecam
PackageName: PhoneCam
PackageUrl: https://github.com/epawan/phonecam
License: MIT
LicenseUrl: https://github.com/epawan/phonecam/blob/main/LICENSE
ShortDescription: Use an Android phone as a webcam
Description: Streams the phone camera over USB or Wi-Fi to the OBS Virtual Camera. Requires OBS Studio.
Moniker: phonecam
Tags:
- webcam
- android
- camera
- scrcpy
ReleaseNotesUrl: https://github.com/epawan/phonecam/releases/tag/v{ver}
ManifestType: defaultLocale
ManifestVersion: 1.6.0
""")
print(f"wrote manifests for {ver} (sha256 {sha})")
