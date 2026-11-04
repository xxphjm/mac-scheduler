# 參與貢獻

感謝你願意幫忙！

## 開發環境

不需要安裝任何套件：

```bash
python3 src/mac_scheduler.py --demo     # 示範模式：使用假資料和模擬的 launchctl，不會動到系統
python3 tests/smoke_test.py             # 冒煙測試
./scripts/build_app.sh                  # 建置 dist/MacScheduler.app
```

示範模式在 Linux 上也能執行，CI 會在 Ubuntu 和 macOS 上都跑一次。

## 程式結構

`src/mac_scheduler.py` 是單一檔案，刻意這樣設計，讓使用者不必安裝任何東西，也能輕鬆檢查全部原始碼。檔案內容依序是：

1. 工具函式與 launchctl 包裝
2. 工作清單、設定檢查（`lint`）、動作、儲存
3. 日誌、cron、系統資訊
4. App 模式（背景伺服器、閒置自動結束）
5. `DemoSim`：示範模式用的假系統
6. HTTP handler
7. `INDEX_HTML`：內嵌的前端（原生 JS，沒有建置步驟）

## 原則

- **零相依**：只使用 Python 標準函式庫，以及 macOS 內建的指令（`launchctl`、`plutil`、`crontab`、`pmset`、`open`）。
- **相容 Python 3.8**：不要使用 `match` 或 `X | Y` 型別語法。
- **安全第一**：只監聽 127.0.0.1，所有 API 都需要權杖；需要 root 的操作只產生指令，不直接執行；修改前要先備份。
- **改動 launchd 行為時**：請同時更新 `DemoSim`，並補上冒煙測試。

## 歡迎的貢獻

- 介面翻譯（英文、簡體中文、日文…）
- 支援更多 plist 鍵（例如 `SoftResourceLimits`、`MachServices`）
- 用原生的 Swift 啟動器取代 shell 腳本，讓簽署與公證更順利
- Homebrew cask

## 回報問題

請附上：macOS 版本、Python 版本（`python3 --version`），以及 `~/Library/Logs/MacScheduler.log` 的相關內容。**貼出 plist 或日誌前，請先移除裡面的密碼和 API 金鑰。**
