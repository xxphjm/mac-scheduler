#!/bin/bash
# 開發用編譯監看器：.build-request 檔案每次被修改，就重新編譯原生 App，結果寫到 build.log。
# 若 .build-request 內容含有 run，編譯成功後會重新開啟 App。按 Ctrl+C 結束。
cd "$(dirname "$0")/.." || exit 1
touch .build-request
last=""
echo "Mac 排程管理器：編譯監看中（Ctrl+C 結束）"
while true; do
  cur=$(stat -f %m .build-request 2>/dev/null || echo 0)
  if [ "$cur" != "$last" ]; then
    last=$cur
    echo "▸ $(date '+%H:%M:%S') 開始編譯…"
    { echo "=== $(date) ==="; ./scripts/build_native.sh; echo "EXIT=$?"; } > build.log 2>&1
    result=$(tail -1 build.log)
    echo "  $result"
    if [ "$result" = "EXIT=0" ] && grep -q run .build-request; then
      pkill -x MacScheduler 2>/dev/null; sleep 1
      open dist/MacScheduler.app
      echo "  已開啟 App"
    fi
  fi
  sleep 2
done
