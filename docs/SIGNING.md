# 簽署與公證（讓下載的人打開時不跳警告）

macOS 的 Gatekeeper 會擋下所有「從網路下載、而且沒有經過 Apple 公證」的 App。
要讓別人下載 zip、解壓縮後直接雙擊就能開，**唯一的方法**是用 Developer ID 簽署並送 Apple 公證。

## 需要準備

1. 加入 [Apple Developer Program](https://developer.apple.com/programs/)（每年 99 美元，個人身分即可）
2. 建立 **Developer ID Application** 憑證，匯出成 `.p12`
3. 到 [appleid.apple.com](https://appleid.apple.com) 建立一組「App 專用密碼」（公證用）

## 方法 A：讓 GitHub Actions 自動處理（推薦）

到 repo 的 **Settings › Secrets and variables › Actions**，新增下列 secrets：

| Secret | 內容 |
|---|---|
| `MACOS_CERT_P12` | `base64 -i cert.p12 \| pbcopy` 複製出的內容 |
| `MACOS_CERT_PASSWORD` | 匯出 .p12 時設定的密碼 |
| `CODESIGN_IDENTITY` | 例如 `Developer ID Application: Your Name (ABCDE12345)` |
| `APPLE_ID` | 你的 Apple ID 電子郵件 |
| `APPLE_TEAM_ID` | 10 碼的 Team ID |
| `APPLE_APP_PASSWORD` | 上面建立的 App 專用密碼 |

之後推送標籤就會自動建置、簽署、公證，並發佈 Release：

```bash
git tag v1.1.0 && git push --tags
```

沒有設定這些 secrets 時，一樣會發佈 Release，只是沒有經過公證。

## 方法 B：在自己的 Mac 上處理

```bash
xcrun notarytool store-credentials my-notary --apple-id you@example.com --team-id ABCDE12345 --password xxxx-xxxx-xxxx-xxxx
CODESIGN_IDENTITY="Developer ID Application: Your Name (ABCDE12345)" NOTARY_PROFILE=my-notary ./scripts/build_app.sh 1.1.0
```

需要先安裝 Xcode 命令列工具，`build_app.sh` 才能編譯原生啟動器（`packaging/launcher.c`）。公證需要原生執行檔，純 shell 腳本的啟動器無法通過公證。

## 驗證

```bash
spctl -a -vv dist/MacScheduler.app     # 應顯示 accepted / source=Notarized Developer ID
```

## 不付費的替代方案

請對方改用一行指令安裝（用 `curl` 下載的檔案不會被加上隔離標記）：

```bash
curl -fsSL https://raw.githubusercontent.com/<OWNER>/mac-scheduler/main/scripts/install.sh | bash
```
