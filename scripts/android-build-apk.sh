#!/usr/bin/env bash
# Run the Android app's JVM unit tests and build its unsigned arm64 release APK,
# inside the pinned Android image, from the repository's root (android-apk.yml,
# docs/building.md#android-app). No signing key comes in here:
# scripts/android-sign-apk.sh signs the APK in a container of its own (ADR 0515).
#
#   VERSION_NAME=0.81.0-dev.3 VERSION_CODE=8100003 bash scripts/android-build-apk.sh
#
# Leaves android/app/build/outputs/apk/arm64/release/app-arm64-release-unsigned.apk.
set -euo pipefail
: "${VERSION_NAME:?VERSION_NAME is required}" "${VERSION_CODE:?VERSION_CODE is required}"

# The image defaults to Java 21; the app builds with 17, as the spike did.
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export PATH="$JAVA_HOME/bin:$PATH"
if [[ "$(java -version 2>&1)" != *'version "17.'* ]]; then
  echo '::error::the Android image has no JDK 17 at /usr/lib/jvm/java-17-openjdk-amd64'
  exit 1
fi

# Chaquopy compiles the bundled Python with a build Python of the app's minor
# version (android/README.md). uv, checked against requirements/runtime-manifest.json,
# installs the one this uv release pins for 3.13.
bash scripts/fetch-uv.sh linux amd64 /tmp/uv
/tmp/uv/bin/uv python install 3.13
BUILD_PYTHON=$(UV_PYTHON_PREFERENCE=only-managed /tmp/uv/bin/uv python find 3.13)

cd android
echo "sdk.dir=$ANDROID_HOME" > local.properties
./gradlew --no-daemon --console=plain \
  -PbuildPython="$BUILD_PYTHON" \
  -PistaryoVersionName="$VERSION_NAME" \
  -PistaryoVersionCode="$VERSION_CODE" \
  -PistaryoUnsignedRelease=true \
  testArm64DebugUnitTest assembleArm64Release
