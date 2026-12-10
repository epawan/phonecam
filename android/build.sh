#!/usr/bin/env bash
# Build PhoneCam Remote APK with the Android SDK tools directly (no Gradle, no downloads).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK="${ANDROID_HOME:-$HOME/Android/Sdk}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-34/android.jar"
OUT="$HERE/build"
KEYSTORE="$HERE/debug.keystore"
VERSION_NAME="${PHONECAM_VERSION_NAME:-0.3.0}"
VERSION_NAME="${VERSION_NAME#v}"

rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"

echo "==> Compiling resources"
"$BT/aapt2" compile --dir "$HERE/res" -o "$OUT/res.zip"

echo "==> Linking manifest + resources (no R.java: d8 34 crashes on nested classes)"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$JAR" --manifest "$HERE/AndroidManifest.xml" \
  -R "$OUT/res.zip" --auto-add-overlay --min-sdk-version 26 --target-sdk-version 34 \
  --version-name "$VERSION_NAME"

echo "==> Compiling Java"
javac --release 8 -Xlint:-options -classpath "$JAR" -d "$OUT/classes" \
  $(find "$HERE/src" -name '*.java')

# d8 34 crashes on inner/nested/anonymous classes (javac names them Outer$Inner.class, Outer$1.class).
BAD="$(find "$OUT/classes" -name '*$*.class')"
if [ -n "$BAD" ]; then
  echo "ERROR: classes with '\$' in the name break d8 34. Move each to its own top-level file:" >&2
  echo "$BAD" >&2
  exit 1
fi

echo "==> Dexing"
"$BT/d8" --release --min-api 26 --lib "$JAR" --output "$OUT/dex" \
  $(find "$OUT/classes" -name '*.class')

echo "==> Packaging"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
python3 -I -c 'import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "a", zipfile.ZIP_DEFLATED) as z:
    z.write(sys.argv[2], "classes.dex")' "$OUT/unsigned.apk" "$OUT/dex/classes.dex"
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "==> Signing"
if [ -n "${PHONECAM_KEYSTORE:-}" ]; then
  "$BT/apksigner" sign --ks "$PHONECAM_KEYSTORE" --ks-pass env:PHONECAM_KEYSTORE_PASSWORD \
    --ks-key-alias "$PHONECAM_KEY_ALIAS" --key-pass env:PHONECAM_KEY_PASSWORD \
    --out "$OUT/PhoneCamRemote.apk" "$OUT/aligned.apk"
else
  if [ ! -f "$KEYSTORE" ]; then
    echo "==> Creating local signing key"
    keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
      -alias phonecam -keyalg RSA -keysize 2048 -validity 10000 \
      -dname "CN=PhoneCam Remote" >/dev/null 2>&1
  fi
  "$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/PhoneCamRemote.apk" "$OUT/aligned.apk"
fi

echo "Built: $OUT/PhoneCamRemote.apk ($VERSION_NAME)"
