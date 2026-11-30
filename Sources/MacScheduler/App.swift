import AppKit
import SwiftUI

@main
struct MacSchedulerApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateVar private var store = AppStore()

    var body: some Scene {
        WindowGroup("Mac 排程管理器", id: "main") {
            ContentView()
                .environment(store)
                .frame(minWidth: 960, minHeight: 600)
                .task { await store.refreshAll() }
        }
        .defaultSize(width: 1280, height: 820)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("新增排程…") { store.showNewSheet = true }
                    .keyboardShortcut("n")
            }
            CommandGroup(after: .toolbar) {
                Button("重新整理") { Task { await store.refreshAll() } }
                    .keyboardShortcut("r")
                Divider()
                Button("我的排程") { store.section = .mine }.keyboardShortcut("1")
                Button("系統與第三方") { store.section = .system }.keyboardShortcut("2")
                Button("即將執行") { store.section = .upcoming }.keyboardShortcut("3")
                Button("說明與工具") { store.section = .help }.keyboardShortcut("4")
            }
            CommandGroup(replacing: .help) {
                Button("常見問題") { store.section = .help }
                Button("開啟備份資料夾") {
                    try? FileManager.default.createDirectory(at: BACKUP_DIR, withIntermediateDirectories: true)
                    NSWorkspace.shared.open(BACKUP_DIR)
                }
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
