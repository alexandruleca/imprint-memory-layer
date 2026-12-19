#!/usr/bin/env bash
# Sign the Android app's APK inside the pinned Android image, in a container
# started without a network (android-apk.yml, docs/building.md#android-app, ADR 0515).
#
#   KIND=release|test bash android-sign-apk.sh [folder, /sign by default]
#
# The folder holds unsigned.apk. With KIND=release it also holds the release key the
# job copied in: keystore.p12 and the files store-pass, key-pass and alias.
# With KIND=test this script makes a throwaway key, which goes with the container.
# Passwords reach keytool and apksigner as files, never on a command line.
#
# Writes to the folder's out/: the signed APK (istaryo-android-arm64.apk, or
# istaryo-android-arm64-test.apk for a test build), apksigner-verify.txt,
# badging.txt and, for a test build, test-signing-cert.sha256.
set -euo pipefail
cd "${1:-/sign}"
TOOLS="$ANDROID_HOME/build-tools/36.0.0"
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export PATH="$JAVA_HOME/bin:$PATH"
mkdir -p out

case "${KIND:-}" in
  release)
    APK=istaryo-android-arm64.apk
    for file in keystore.p12 store-pass key-pass alias; do
      test -s "$file" || { echo "::error::the release key's $file is missing"; exit 1; }
    done
    ;;
  test)
    APK=istaryo-android-arm64-test.apk
    (umask 077 && head -c 32 /dev/urandom | base64 > store-pass)
    cp store-pass key-pass  # one password, as PKCS12 keeps it
    printf istaryo-test > "./alias"
    keytool -genkeypair -keystore keystore.p12 -storetype PKCS12 -alias istaryo-test \
      -keyalg RSA -keysize 3072 -validity 2 -dname 'CN=Istaryo test build' -storepass:file store-pass
    keytool -exportcert -keystore keystore.p12 -storetype PKCS12 -alias istaryo-test \
      -storepass:file store-pass -file test-cert.der
    sha256sum test-cert.der | cut -d' ' -f1 > out/test-signing-cert.sha256
    ;;
  *)
    echo "::error::KIND must be release or test, not '${KIND:-}'"
    exit 1
    ;;
esac

# Native libraries stay uncompressed and 16 KB aligned (android/README.md);
# apksigner keeps the alignment zipalign gives them. Android 11 (minSdk 30),
# the app's minimum, reads scheme v2, so the JAR signature (v1) is left out, and so is v4's
# separate .idsig file.
"$TOOLS/zipalign" -P 16 -f 4 unsigned.apk aligned.apk
"$TOOLS/apksigner" sign --ks keystore.p12 --ks-type PKCS12 --ks-key-alias "$(cat alias)" \
  --ks-pass file:store-pass --key-pass file:key-pass \
  --v1-signing-enabled false --v2-signing-enabled true --v3-signing-enabled true --v4-signing-enabled false \
  --alignment-preserved --out "out/$APK" aligned.apk
rm -f keystore.p12 store-pass key-pass alias

"$TOOLS/zipalign" -c -P 16 4 "out/$APK"
"$TOOLS/apksigner" verify --verbose --print-certs "out/$APK" > out/apksigner-verify.txt
"$TOOLS/aapt2" dump badging "out/$APK" > out/badging.txt
