#!/bin/bash
# Mac 排程管理器 啟動器：找一個可用的 Python 3，啟動（或喚回）背景程式並開啟視窗
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
LOG="$HOME/Library/Logs/MacScheduler.log"
mkdir -p "$HOME/Library/Logs"
PY=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$c" ] && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)' >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  osascript -e 'display alert "Mac 排程管理器" message "找不到 Python 3。請在終端機執行「xcode-select --install」安裝 Apple 命令列工具，或用 Homebrew 安裝 python，然後再開啟一次。" as critical'
  exit 1
fi
exec "$PY" "$RES/mac_scheduler.py" --launch >>"$LOG" 2>&1
