#!/usr/bin/env bash
# Build PhoneCam Remote APK with the Android SDK tools directly (no Gradle, no downloads).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK="${ANDROID_HOME:-$HOME/Android/Sdk}"
BT="$SDK/build-tools/34.0.0"
JAR="$SDK/platforms/android-34/android.jar"
OUT="$HERE/build"
KEYSTORE="$HERE/debug.keystore"

rm -rf "$OUT"
mkdir -p "$OUT/classes" "$OUT/dex"

echo "==> Linking manifest"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$JAR" --manifest "$HERE/AndroidManifest.xml"

echo "==> Compiling Java"
javac --release 8 -Xlint:-options -classpath "$JAR" -d "$OUT/classes" \
  $(find "$HERE/src" -name '*.java')

echo "==> Dexing"
"$BT/d8" --release --min-api 26 --lib "$JAR" --output "$OUT/dex" \
  $(find "$OUT/classes" -name '*.class')

echo "==> Packaging"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
python3 -I -c 'import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "a", zipfile.ZIP_DEFLATED) as z:
    z.write(sys.argv[2], "classes.dex")' "$OUT/unsigned.apk" "$OUT/dex/classes.dex"
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

if [ ! -f "$KEYSTORE" ]; then
  echo "==> Creating local signing key"
  keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias phonecam -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=PhoneCam Remote" >/dev/null 2>&1
fi

echo "==> Signing"
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/PhoneCamRemote.apk" "$OUT/aligned.apk"

echo "Built: $OUT/PhoneCamRemote.apk"
