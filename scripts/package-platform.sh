#!/usr/bin/env bash
# Stage one target; never reuse an Electron executable from a different arch.
set -euo pipefail
PLATFORM="${1:?usage: package-platform.sh os/arch}"
OS="${PLATFORM%/*}"
ARCH="${PLATFORM#*/}"
case "$PLATFORM" in
    linux/amd64|linux/arm64|darwin/arm64|windows/amd64) ;;
    # Intel macOS (darwin/amd64) is not supported (ADR 0111).
    *) echo "Unsupported release platform: $PLATFORM" >&2; exit 1 ;;
esac
EXT=""
[ "$OS" != windows ] || EXT=".exe"
NAME="imprint-$OS-$ARCH"
STAGE="dist/$NAME"
SOURCE_BIN="bin/$NAME$EXT"
[ -f "$SOURCE_BIN" ] || { echo "Missing $SOURCE_BIN; run make all" >&2; exit 1; }
command -v rsync >/dev/null
command -v python3 >/dev/null
rm -rf "$STAGE"
mkdir -p "$STAGE"
rsync -a --exclude-from=.releaseignore ./ "$STAGE/"
mkdir -p "$STAGE/bin"
cp "$SOURCE_BIN" "$STAGE/bin/imprint$EXT"
chmod +x "$STAGE/bin/imprint$EXT"
# The istaryo command runs the same binary: a relative link where tar keeps
# links, a copy in the Windows zip, which older updaters overlay as it is.
if [ "$OS" = windows ]; then
    cp "$SOURCE_BIN" "$STAGE/bin/istaryo$EXT"
else
    ln -s "imprint$EXT" "$STAGE/bin/istaryo$EXT"
fi
bash scripts/fetch-uv.sh "$OS" "$ARCH" "$STAGE"
VOICE_TARGET=""
case "$PLATFORM" in
    linux/amd64) VOICE_TARGET=linux-x64 ;;
    windows/amd64) VOICE_TARGET=windows-x64 ;;
esac
if [ -n "$VOICE_TARGET" ]; then
    ENGINE="build/voice/voice-engine-$VOICE_TARGET"
    if [ -d "$ENGINE" ]; then
        cp -R "$ENGINE" "$STAGE/imprint/voice-engine"
        if [ "$OS" != windows ]; then chmod +x "$STAGE/imprint/voice-engine/live-native/$VOICE_TARGET/llama-liquid-audio-server"; fi
    elif [ "${REQUIRE_VOICE_ENGINE:-0}" = 1 ]; then
        echo "Missing native speech engine: $ENGINE" >&2; exit 1
    fi
fi
case "$OS" in
    linux) UI="build/electron/linux-$ARCH/imprint-ui"; UI_NAME="imprint-ui" ;;
    darwin) UI="build/electron/imprint-ui.app"; UI_NAME="imprint-ui.app" ;;
    windows) UI="build/electron/imprint-ui.exe"; UI_NAME="imprint-ui.exe" ;;
esac
if [ -e "$UI" ]; then
    cp -R "$UI" "$STAGE/bin/$UI_NAME"
    [ "$OS" != linux ] || chmod +x "$STAGE/bin/$UI_NAME"
elif [ "${REQUIRE_ELECTRON:-0}" = 1 ]; then
    echo "Missing Electron app: $UI" >&2; exit 1
else
    echo "[!] $UI absent; packaging browser dashboard only" >&2
fi
python3 scripts/validate-release.py "$STAGE" "$PLATFORM"
if [ "$OS" = windows ]; then
    rm -f "dist/$NAME.zip"
    python3 - "$NAME" <<'PY'
import shutil, sys
shutil.make_archive('dist/' + sys.argv[1], 'zip', 'dist', sys.argv[1])
PY
else
    tar -czf "dist/$NAME.tar.gz" -C dist "$NAME"
fi
echo "[+] Packaged $NAME (staged tree retained at $STAGE)"
