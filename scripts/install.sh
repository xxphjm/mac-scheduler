#!/bin/bash
# 一行安裝 Mac 排程管理器（下載最新版到「應用程式」資料夾）
#   curl -fsSL https://raw.githubusercontent.com/<OWNER>/mac-scheduler/main/scripts/install.sh | bash
#
# 用 curl 下載、ditto 解壓縮的檔案不會被加上隔離標記，所以 Gatekeeper 不會擋。
# 這個腳本只會寫入 /Applications（或 ~/Applications）下的 MacScheduler.app。
set -euo pipefail

REPO="${MACSCHEDULER_REPO:-<OWNER>/mac-scheduler}"
APP_NAME="MacScheduler.app"

if [ "$(uname)" != "Darwin" ]; then
  echo "這個工具只支援 macOS。" >&2; exit 1
fi

echo "▸ 查詢 $REPO 的最新版本…"
URL="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" \
  | grep -o '"browser_download_url": *"[^"]*\.zip"' | head -1 | sed 's/.*"\(https[^"]*\)"/\1/')"
if [ -z "$URL" ]; then
  echo "找不到可下載的版本，請到 https://github.com/$REPO/releases 手動下載。" >&2; exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "▸ 下載 $URL"
curl -fL --progress-bar "$URL" -o "$TMP/app.zip"
ditto -x -k "$TMP/app.zip" "$TMP/out"
[ -d "$TMP/out/$APP_NAME" ] || { echo "壓縮檔內容不正確" >&2; exit 1; }

DEST="/Applications"; [ -w "$DEST" ] || DEST="$HOME/Applications"
mkdir -p "$DEST"
if [ -d "$DEST/$APP_NAME" ]; then
  echo "▸ 取代舊版本"
  rm -rf "${DEST:?}/$APP_NAME"
fi
ditto "$TMP/out/$APP_NAME" "$DEST/$APP_NAME"
xattr -dr com.apple.quarantine "$DEST/$APP_NAME" 2>/dev/null || true

echo "✓ 已安裝到 $DEST/$APP_NAME"
open "$DEST/$APP_NAME"
