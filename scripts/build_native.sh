#!/bin/bash
# 建置原生 SwiftUI 版 MacScheduler.app（需要 macOS 14+ 與 Xcode 或 Xcode 命令列工具）
#
#   ./scripts/build_native.sh                # 建置到 dist/
#   ./scripts/build_native.sh 2.0.0          # 指定版本
#   ./scripts/build_native.sh --install      # 建置後安裝到「應用程式」並開啟
#   ./scripts/build_native.sh --universal    # 同時支援 Apple Silicon 與 Intel（需要完整 Xcode）
#
# 選用環境變數：BUNDLE_ID、CODESIGN_IDENTITY、NOTARY_PROFILE（見 docs/SIGNING.md）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INSTALL=0; UNIVERSAL=0; VERSION=""
for arg in "$@"; do
  case "$arg" in
    --install) INSTALL=1 ;;
    --universal) UNIVERSAL=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) VERSION="$arg" ;;
  esac
done
if [ -z "$VERSION" ]; then
  VERSION="$(git -C "$ROOT" describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
  VERSION="${VERSION:-2.0.0}"
fi
BUNDLE_ID="${BUNDLE_ID:-io.github.mac-scheduler}"
DIST="$ROOT/dist"
APP="$DIST/MacScheduler.app"
C="$APP/Contents"
mkdir -p "$DIST"


if [ "${MACSCHED_DIAG:-0}" = 1 ]; then
  set +e +o pipefail
  echo "--- 環境診斷 ---"
  SDK="$(xcrun --show-sdk-path 2>/dev/null)"
  for f in SwiftUI SwiftUICore; do
    for i in "$SDK"/System/Library/Frameworks/$f.framework/Modules/$f.swiftmodule/arm64e-apple-macos.swiftinterface; do
      echo "[$f] $i"; grep -n "macro State\b\|macro State(\|SwiftUIMacros" "$i" | head -8
    done
  done
  echo "[plugins]"; ls /Library/Developer/CommandLineTools/usr/lib/swift/host/plugins/
  echo "[pkgutil]"; pkgutil --pkg-info=com.apple.pkg.CLTools_Executables 2>&1 | head -3
  echo "--- 診斷結束 ---"
  set -e -o pipefail
fi
echo "▸ 編譯 Swift（release）…"
cd "$ROOT"
if [ "$UNIVERSAL" = 1 ]; then
  swift build -c release --arch arm64 --arch x86_64
  BIN_DIR="$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)"
else
  swift build -c release
  BIN_DIR="$(swift build -c release --show-bin-path)"
fi

echo "▸ 組裝 MacScheduler.app  版本 $VERSION"
rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Resources"
cp "$BIN_DIR/MacScheduler" "$C/MacOS/MacScheduler"
sed -e "s/__VERSION__/$VERSION/g" -e "s/__BUNDLE_ID__/$BUNDLE_ID/g" "$ROOT/packaging/Info.plist" > "$C/Info.plist"
plutil -remove LSUIElement "$C/Info.plist" 2>/dev/null || true
plutil -replace LSMinimumSystemVersion -string "14.0" "$C/Info.plist"
plutil -replace NSPrincipalClass -string "NSApplication" "$C/Info.plist"
printf 'APPL????' > "$C/PkgInfo"
cp "$ROOT/assets/AppIcon.icns" "$C/Resources/AppIcon.icns"
for l in "$ROOT"/packaging/*.lproj; do cp -R "$l" "$C/Resources/"; done
plutil -lint "$C/Info.plist" >/dev/null

if [ -n "${CODESIGN_IDENTITY:-}" ]; then
  echo "▸ 簽署：$CODESIGN_IDENTITY"
  codesign --force --options runtime --timestamp -s "$CODESIGN_IDENTITY" "$APP"
else
  codesign --force -s - "$APP"
fi

ZIP="$DIST/MacScheduler-$VERSION.zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
if [ -n "${NOTARY_PROFILE:-}" ] && [ -n "${CODESIGN_IDENTITY:-}" ]; then
  echo "▸ 送 Apple 公證…"
  xcrun notarytool submit "$ZIP" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$APP"
  rm -f "$ZIP" && ditto -c -k --keepParent "$APP" "$ZIP"
fi

echo "▸ 製作 DMG…"
DMG="$DIST/MacScheduler-$VERSION.dmg"
STAGE="$(mktemp -d)"
ditto "$APP" "$STAGE/MacScheduler.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "MacScheduler $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
if [ -n "${CODESIGN_IDENTITY:-}" ]; then
  codesign --force --timestamp -s "$CODESIGN_IDENTITY" "$DMG"
  if [ -n "${NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG"
  fi
fi
echo "✓ 完成：$APP"
echo "✓ 完成：$DMG"

if [ "$INSTALL" = 1 ]; then
  DEST="/Applications"; [ -w "$DEST" ] || DEST="$HOME/Applications"
  mkdir -p "$DEST"
  rm -rf "${DEST:?}/MacScheduler.app"
  ditto "$APP" "$DEST/MacScheduler.app"
  echo "✓ 已安裝到 $DEST/MacScheduler.app"
  open "$DEST/MacScheduler.app"
fi
