<p align="center"><img src="assets/icon.png" width="128" alt="Mac 排程管理器圖示"></p>

<h1 align="center">Mac 排程管理器</h1>

<p align="center">
用圖形介面檢視、建立、除錯 macOS 的 <b>launchd</b> 與 <b>cron</b> 排程。<br>
單一 Python 檔、零相依套件、只在本機執行。
</p>

<p align="center">
<a href="README.en.md">English</a> ·
<a href="#安裝">安裝</a> ·
<a href="#功能">功能</a> ·
<a href="#常見問題">常見問題</a>
</p>

![排程總覽](docs/screenshots/jobs.png)

## 為什麼做這個

macOS 用 launchd 管理背景排程，但 Apple 沒有提供圖形介面。想讓 Python 腳本每天定時執行，就得手寫 XML plist、記住 `launchctl bootstrap gui/501 …` 這類指令。出錯時也只會看到一個結束碼 `78`，很難知道問題在哪。

這個工具把這些都做成圖形介面，並且會主動指出最常見的錯誤，例如路徑用了 `~`、找不到 venv、日誌沒有設定、被隱私權保護擋下。

## 功能

- **總覽**：列出你自己的、全域的、Apple 系統的所有 launchd 項目，顯示狀態、觸發條件、下次執行時間、PID 和結束碼（附中文說明）。
- **一鍵操作**：載入、卸載、重新載入、立即執行、重新啟動、停止、啟用、停用、複製、刪除。
- **完整編輯器**
  - 用表單設定所有常用 plist 參數，也可以直接編輯 XML，兩邊會同步。
  - 定時排程用下拉選單設定，例如「平日 08:45」，並即時預覽接下來的執行時間。
  - 提供「快速設定 Python 腳本」和常用範本：每天、平日、間隔、登入時、常駐服務、監看資料夾。
- **設定檢查**：即時抓出 `~` 路徑、執行檔不存在、缺少執行權限、`/usr/bin/python3` 看不到 venv 套件、TCC 隱私權等問題。
- **日誌檢視**：查看 stdout 和 stderr，錯誤行會標成紅色，可以自動更新，也能用「主機」App 開啟。
- **執行狀態**：顯示 `launchctl print` 的完整輸出與解析結果。
- **即將執行**：用時間軸列出未來 24 小時到 30 天內 launchd 與 cron 的所有執行時間。
- **Cron 編輯器**：表格或原始內容兩種模式，提供範本、說明、停用切換和下次執行時間。
- **系統工具**：產生定時喚醒的 `pmset` 指令，附常見問題排解與 launchctl 速查。
- **安全**
  - 只監聽 `127.0.0.1`，並用隨機權杖保護 API，同時檢查 Host 標頭以防止 DNS rebinding。
  - 修改或刪除前會自動備份到 `~/.mac_scheduler_backups/`。
  - 需要 root 權限的操作不會直接執行，而是產生 `sudo` 指令讓你自己執行。

| 編輯器 | 日誌 | 即將執行 |
|---|---|---|
| ![編輯器](docs/screenshots/editor.png) | ![日誌](docs/screenshots/logs.png) | ![時間軸](docs/screenshots/timeline.png) |

## 安裝

需求：macOS 11 以上，以及 Python 3.8 以上。系統內建的 `/usr/bin/python3` 就可以用；如果還沒安裝命令列工具，請先執行 `xcode-select --install`。

### 方法 1：一行指令安裝（推薦）

```bash
curl -fsSL https://raw.githubusercontent.com/<OWNER>/mac-scheduler/main/scripts/install.sh | bash
```

這個指令會下載最新版本，安裝到「應用程式」資料夾後開啟。用 `curl` 下載的檔案不會被加上隔離標記，所以 Gatekeeper 不會阻擋。

### 方法 2：從原始碼建置

```bash
git clone https://github.com/<OWNER>/mac-scheduler.git
cd mac-scheduler
./scripts/build_app.sh --install
```

### 方法 3：不安裝，直接執行

```bash
python3 src/mac_scheduler.py          # 開啟瀏覽器
python3 src/mac_scheduler.py --demo   # 示範模式：使用假資料，不會動到系統
```

### 方法 4：下載 Release 的 zip

從 [Releases](https://github.com/<OWNER>/mac-scheduler/releases) 下載 zip。如果這個版本沒有經過 Apple 公證，第一次開啟會被 Gatekeeper 擋下，請擇一處理：
- 到「系統設定 › 隱私權與安全性」，按「強制打開」；或
- 執行 `xattr -dr com.apple.quarantine /Applications/MacScheduler.app`

> 維護者若要發佈經過公證、下載後不會跳警告的版本，請見 [docs/SIGNING.md](docs/SIGNING.md)。
>
> 這個 App 不是惡意軟體。Gatekeeper 會阻擋所有沒有付費簽署的下載程式。全部原始碼都在這個 repo，不到兩千行，歡迎自行檢查。

## 使用方式

- **開啟與關閉**：開啟 App 後，會在背景啟動本機伺服器，並以獨立視窗開啟（需要 Chrome、Edge 或 Brave，否則使用預設瀏覽器）。
  - 關閉視窗後，閒置 15 分鐘會自動結束；也可以按右上角的 ⏻ 立即結束。
  - 再次開啟 App 會回到同一個背景程式。
- **App 結束不會影響排程**：排程本身由 macOS 執行，跟這個 App 有沒有開著無關。
- **日誌位置**：
  - App 本身的日誌：`~/Library/Logs/MacScheduler.log`
  - 狀態檔：`~/Library/Application Support/MacScheduler/`

## 常見問題

<details><summary><b>結束碼 78 或 127？</b></summary>

代表找不到執行檔。launchd 不會展開 `~`，PATH 也只有 `/usr/bin:/bin:/usr/sbin:/sbin`，所以所有路徑都要寫絕對路徑。編輯器的「設定檢查」會標出這類問題。
</details>

<details><summary><b>手動執行正常，排程執行就失敗？</b></summary>

通常是兩者的環境不同。請直接指定 venv 裡的 python，例如 `…/.venv/bin/python`，或在「環境變數」裡設定 `PATH`。
</details>

<details><summary><b>出現 Operation not permitted？</b></summary>

這是 macOS 隱私權保護（TCC）擋住了程式存取「文件」、「桌面」、「下載」或外接磁碟。請到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」，加入對應的直譯器。
</details>

<details><summary><b>Mac 睡眠時排程沒有執行？</b></summary>

`StartCalendarInterval` 錯過的執行，會在喚醒後補跑一次；`StartInterval` 錯過的則不會補跑。如果需要準時執行，可以在「系統與說明」產生 `pmset` 喚醒指令。
</details>

## 專案結構

```
src/mac_scheduler.py      主程式（後端 API + 內嵌的單頁前端）
packaging/                App bundle 的 Info.plist、啟動器、在地化名稱
scripts/build_app.sh      建置 .app 與 zip（支援 Developer ID 簽署與公證）
scripts/install.sh        一行安裝腳本
packaging/launcher.c      原生啟動器（公證需要）
docs/SIGNING.md           簽署與公證說明
tests/smoke_test.py       以示範模式測試主要 API
tools/make_icon.py        產生 App 圖示
```

## 參與貢獻

歡迎提出 Issue 和 PR，詳見 [CONTRIBUTING.md](CONTRIBUTING.md)。開發時建議使用 `--demo` 模式，不會影響你的系統。

## 授權

[MIT](LICENSE)
