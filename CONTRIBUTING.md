# Contributing to PhoneCam

Read the architecture and streaming sections of [docs/DESIGN.md](docs/DESIGN.md) before changing
the streaming core. Check the implementation when the design and current behavior differ.

| Path | Purpose |
| --- | --- |
| `phonecam`, `phonecam-gui` | CLI and Linux GTK desktop app |
| `phonecam_core/` | ADB transport, stream decoding, virtual camera output, and control API |
| `android/` | Android remote and APK build script |
| `tests/` | Automated tests |
| `install.sh`, `install.ps1`, `packaging/` | Installers and package builds |
| `.github/workflows/` | CI and releases |

## Set up a development environment

### Linux

CI runs the Linux suite on Debian 13. Install the test dependencies:

```sh
sudo apt install python3 python3-gi python3-gi-cairo \
  gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-tools \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav gir1.2-gtk-4.0 gir1.2-adw-1 xvfb xauth
```

For real-phone testing, follow the Linux source installation in [README.md](README.md).
To run the daemon with a synthetic stream and an in-process output sink:

```sh
./phonecam start --source fake --sink appsink --no-preview
```

Keep Linux dependencies in system packages. The core uses the Python standard library and
accesses GStreamer through PyGObject.

### Windows

Use the PowerShell source installer in [README.md](README.md) for the runtime and OBS Virtual
Camera setup. For development from the checkout, use the Python launcher:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install av pyvirtualcam numpy
.\.venv\Scripts\python.exe -m phonecam_core.cli start --open-ui
```

Keep platform-specific imports lazy or guard them with `osdeps.IS_WINDOWS` so the core can
import on both platforms. Windows support is new. CI checks imports and installer syntax,
and the release workflow smoke-tests the packaged CLI. A real-phone test with OBS Virtual
Camera is still pending.

### Android remote

Use JDK 21, Python 3, and the Android SDK with `build-tools;34.0.0` and
`platforms;android-34`. Set `ANDROID_HOME` if the SDK is outside `~/Android/Sdk`.

```sh
bash android/build.sh
adb install -r android/build/PhoneCamRemote.apk
```

The script builds directly with SDK tools and signs local builds with a debug key. Use
top-level classes or lambdas and look up resources by name. The pinned `d8` tool has trouble
with nested classes, including those in generated `R.java`.

## Run checks

From the repository root:

```sh
python3 -m unittest discover -s tests -v
xvfb-run -a python3 -m unittest discover -s tests -v
python3 -m compileall -q phonecam_core tests
ruff check --no-cache --target-version py313 --select E9,F63,F7,F82 .
```

Use the `xvfb-run` command for a headless run. CI pins Ruff to `0.8.4`.
Keep automated tests off the live virtual camera at `/dev/video10`. Skip tests when their
optional dependencies are missing. The [test guide](tests/README.md) covers the opt-in
loopback test. Use the [manual test guide](docs/MANUAL_TEST.md) for checks with a real phone.

## Submit a pull request

1. Branch from `main` and keep the change focused.
2. Use a Conventional Commits title such as `fix(core): keep the virtual camera open`.
   The title becomes the squash commit message.
3. Explain the change, link the issue when applicable, and report the checks you ran.
4. Add user-visible changes to [CHANGELOG.md](CHANGELOG.md) under **Unreleased**.
5. Wait for CI and review before squash-merging.

## Release and packaging

PhoneCam uses Semantic Versioning. Update `VERSION` in `phonecam_core/__init__.py` and
`versionName` and `versionCode` in `android/AndroidManifest.xml`. Increase `versionCode` on
each release. Move the release notes into a versioned changelog section, add the release
date, and retain an **Unreleased** section for follow-up changes.

After merging the release PR, create and push an annotated `vX.Y.Z` tag. Tags with a
suffix such as `v0.2.0-rc.1` produce a GitHub prerelease. The workflow builds the Android
remote APK, Linux and Windows source archives, the Windows x64 zip, and Debian and Fedora
packages. It publishes the artifacts with checksums and takes release notes from the
matching changelog section. [Release workflow](.github/workflows/release.yml)

On stable tags, configured signing credentials enable APT and DNF publishing to
`gh-pages`, and configured AUR SSH credentials enable AUR updates. Enable GitHub Pages
for the `gh-pages` branch after the first publish. The workflow attaches the AUR build files
and winget manifests to the release. Submit the winget manifests manually to
`microsoft/winget-pkgs`.

`packaging/stage-linux.sh` stages the shared Linux package payload. When changing the
pinned scrcpy release, keep `packaging/versions.env`, `SERVER_VERSION` in
`phonecam_core/__init__.py`, the installers, and the package definitions in sync. To build a
Debian package using a local copy of the server:

```sh
PHONECAM_SERVER_JAR=/path/to/scrcpy-server packaging/deb/build-deb.sh 0.2.0 . out/
```

### Release signing

| GitHub Actions secret | Purpose |
| --- | --- |
| `PHONECAM_GPG_PRIVATE_KEY` | Signs the APT and DNF repositories. The workflow exports the public key as `key.gpg` and `key.asc`. |
| `PHONECAM_GPG_PASSPHRASE` | Unlocks the repository signing key if it has a passphrase. |
| `AUR_SSH_PRIVATE_KEY` | Authenticates the AUR update for `phonecam`. |
| `ANDROID_KEYSTORE_BASE64` | Supplies the base64-encoded Android release keystore. |
| `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD` | Unlock and select the Android release key. |

Without an Android release keystore, the workflow publishes a `*-debugsigned.apk`.
Keep an offline backup of the release keystore so future APKs can update existing installs.

Report security issues privately as described in [SECURITY.md](SECURITY.md), not in public issues.
