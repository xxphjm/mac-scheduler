#!/bin/bash
# 從原始碼建置 MacScheduler.app，輸出到 dist/
#
#   ./scripts/build_app.sh                 # 版本取自 git tag，沒有就用 0.0.0-dev
#   ./scripts/build_app.sh 1.2.0           # 指定版本
#   ./scripts/build_app.sh --install       # 建置後直接安裝到「應用程式」資料夾
#
# 自己在 Mac 上建置的 App 不會帶「隔離標記」，所以 Gatekeeper 不會擋。
#
# 選用的環境變數（正式簽署與公證，需要 Apple Developer Program）：
#   BUNDLE_ID          預設 io.github.mac-scheduler
#   CODESIGN_IDENTITY  例如 "Developer ID Application: Your Name (TEAMID)"；未設定時在 macOS 上做 ad-hoc 簽署
#   NOTARY_PROFILE     xcrun notarytool store-credentials 建立的設定檔名稱；有設定才會送公證
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INSTALL=0
VERSION=""
for arg in "$@"; do
  case "$arg" in
    --install) INSTALL=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) VERSION="$arg" ;;
  esac
done
if [ -z "$VERSION" ]; then
  VERSION="$(git -C "$ROOT" describe --tags --abbrev=0 2>/dev/null | sed 's/^v//' || true)"
  VERSION="${VERSION:-0.0.0-dev}"
fi
BUNDLE_ID="${BUNDLE_ID:-io.github.mac-scheduler}"
APP_NAME="MacScheduler.app"
DIST="$ROOT/dist"
APP="$DIST/$APP_NAME"
C="$APP/Contents"

echo "▸ 建置 $APP_NAME  版本 $VERSION  ($BUNDLE_ID)"
rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Resources"

sed -e "s/__VERSION__/$VERSION/g" -e "s/__BUNDLE_ID__/$BUNDLE_ID/g" "$ROOT/packaging/Info.plist" > "$C/Info.plist"
printf 'APPL????' > "$C/PkgInfo"
cp "$ROOT/packaging/launcher.sh" "$C/Resources/launcher.sh"
chmod 755 "$C/Resources/launcher.sh"
if [ "$(uname)" = "Darwin" ] && command -v clang >/dev/null 2>&1; then
  # 原生啟動器（Universal：Apple Silicon + Intel），簽署與公證需要它
  clang -Os -mmacosx-version-min=11.0 -arch arm64 -arch x86_64 -o "$C/MacOS/MacScheduler" "$ROOT/packaging/launcher.c"
  echo "▸ 已編譯原生啟動器"
else
  # 沒有 clang（或不是 macOS）時，直接用 shell 腳本當啟動器：可以執行，但無法公證
  cp "$ROOT/packaging/launcher.sh" "$C/MacOS/MacScheduler"
  chmod 755 "$C/MacOS/MacScheduler"
  echo "▸ 未編譯原生啟動器（需在 macOS 上用 Xcode 命令列工具建置，才能公證）"
fi
cp "$ROOT/src/mac_scheduler.py" "$C/Resources/mac_scheduler.py"
sed -i.bak "s/^APP_VERSION = .*/APP_VERSION = \"$VERSION\"/" "$C/Resources/mac_scheduler.py" && rm -f "$C/Resources/mac_scheduler.py.bak"
cp "$ROOT/assets/AppIcon.icns" "$C/Resources/AppIcon.icns"
for l in "$ROOT"/packaging/*.lproj; do cp -R "$l" "$C/Resources/"; done

if command -v plutil >/dev/null 2>&1; then plutil -lint "$C/Info.plist" >/dev/null; fi
python3 -m py_compile "$C/Resources/mac_scheduler.py" && rm -rf "$C/Resources/__pycache__"

if [ "$(uname)" = "Darwin" ]; then
  if [ -n "${CODESIGN_IDENTITY:-}" ]; then
    echo "▸ 簽署：$CODESIGN_IDENTITY"
    codesign --force --deep --options runtime --timestamp -s "$CODESIGN_IDENTITY" "$APP"
  else
    echo "▸ ad-hoc 簽署（未設定 CODESIGN_IDENTITY）"
    codesign --force --deep -s - "$APP"
  fi
fi

ZIP="$DIST/MacScheduler-$VERSION.zip"
rm -f "$ZIP"
if command -v ditto >/dev/null 2>&1; then
  ditto -c -k --keepParent "$APP" "$ZIP"
else
  (cd "$DIST" && python3 - "$APP_NAME" "$ZIP" <<'PY'
import os, sys, zipfile
app, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk(app):
        for d in dirs:
            zi = zipfile.ZipInfo(os.path.join(root, d) + "/"); zi.external_attr = (0o40755 << 16) | 0x10; z.writestr(zi, "")
        for f in files:
            p = os.path.join(root, f); zi = zipfile.ZipInfo.from_file(p); zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = ((0o100755 if os.access(p, os.X_OK) else 0o100644) << 16)
            with open(p, "rb") as fh: z.writestr(zi, fh.read())
PY
  )
fi

if [ "$(uname)" = "Darwin" ] && [ -n "${NOTARY_PROFILE:-}" ] && [ -n "${CODESIGN_IDENTITY:-}" ]; then
  echo "▸ 送 Apple 公證（可能需要幾分鐘）"
  xcrun notarytool submit "$ZIP" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$APP"
  rm -f "$ZIP" && ditto -c -k --keepParent "$APP" "$ZIP"
fi
echo "✓ 完成：$ZIP"

if [ "$INSTALL" = 1 ]; then
  DEST="/Applications"; [ -w "$DEST" ] || DEST="$HOME/Applications"
  mkdir -p "$DEST"
  rm -rf "$DEST/$APP_NAME"
  cp -R "$APP" "$DEST/"
  echo "✓ 已安裝到 $DEST/$APP_NAME"
  [ "$(uname)" = "Darwin" ] && open "$DEST/$APP_NAME"
fi
