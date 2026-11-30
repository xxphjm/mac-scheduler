# 更新紀錄

## 2.0.0

- 改寫為原生 SwiftUI App（需要 macOS 14 以上），同時支援 Apple Silicon 與 Intel
- 發佈流程改為建置原生版 App

## 1.1.0

- 包裝成 macOS App：在背景執行、以獨立視窗開啟、重複開啟時沿用同一個背景程式、閒置 15 分鐘自動結束、新增 ⏻ 結束按鈕
- 新增「App 設定」：可選擇是否以獨立視窗開啟
- 背景程式連線中斷時顯示提示
- App 名稱依系統語言顯示「Mac 排程管理器」或「Mac Scheduler」
- 新增 GitHub Actions：CI、自動發佈 Release（可選用 Developer ID 簽署與公證）
- 新增一行安裝腳本

## 1.0.0

- 第一版：launchd 與 cron 的檢視、編輯、操作，日誌、時間軸、設定檢查、示範模式
