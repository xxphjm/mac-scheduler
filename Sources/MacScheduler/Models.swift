import Foundation
import SwiftUI

let HOME = FileManager.default.homeDirectoryForCurrentUser
let USER_UID = getuid()
let BACKUP_DIR = HOME.appendingPathComponent(".mac_scheduler_backups")

enum Scope: String, CaseIterable, Identifiable, Hashable {
    case user, globalAgent, globalDaemon, appleAgent, appleDaemon

    var id: String { rawValue }

    var name: String {
        switch self {
        case .user: return "我的 Agent"
        case .globalAgent: return "全域 Agent"
        case .globalDaemon: return "全域 Daemon"
        case .appleAgent: return "Apple 系統 Agent"
        case .appleDaemon: return "Apple 系統 Daemon"
        }
    }

    var dir: URL {
        switch self {
        case .user: return HOME.appendingPathComponent("Library/LaunchAgents")
        case .globalAgent: return URL(fileURLWithPath: "/Library/LaunchAgents")
        case .globalDaemon: return URL(fileURLWithPath: "/Library/LaunchDaemons")
        case .appleAgent: return URL(fileURLWithPath: "/System/Library/LaunchAgents")
        case .appleDaemon: return URL(fileURLWithPath: "/System/Library/LaunchDaemons")
        }
    }

    var isDaemon: Bool { self == .globalDaemon || self == .appleDaemon }
    var isApple: Bool { self == .appleAgent || self == .appleDaemon }
    var domain: String { isDaemon ? "system" : "gui/\(USER_UID)" }

    var writable: Bool {
        if isApple { return false }
        if self == .user { return true }
        return FileManager.default.isWritableFile(atPath: dir.path)
    }
}

enum JobStatus: String {
    case parseError, disabled, unknown, running, failed, loaded, unloaded

    var title: String {
        switch self {
        case .parseError: return "解析失敗"
        case .disabled: return "已停用"
        case .unknown: return "狀態未知"
        case .running: return "執行中"
        case .failed: return "上次失敗"
        case .loaded: return "已載入"
        case .unloaded: return "未載入"
        }
    }

    var color: Color {
        switch self {
        case .parseError: return .red
        case .running: return .green
        case .failed: return .orange
        case .loaded: return .blue
        case .disabled, .unknown, .unloaded: return .gray
        }
    }
}

struct Job: Identifiable {
    var id: String { path.path }
    let path: URL
    let scope: Scope
    var label: String
    var plist: [String: Any]?
    var error: String?
    var loaded: Bool?
    var pid: Int?
    var lastExit: Int?
    var disabled: Bool?
    var mtime: Date?

    var status: JobStatus {
        if error != nil { return .parseError }
        if disabled == true { return .disabled }
        guard let loaded else { return .unknown }
        if pid != nil { return .running }
        if loaded, let e = lastExit, e != 0 { return .failed }
        return loaded ? .loaded : .unloaded
    }

    func str(_ key: String) -> String? { plist?[key] as? String }

    var args: [String] { (plist?["ProgramArguments"] as? [String]) ?? [] }
    var executable: String { str("Program") ?? args.first ?? "" }

    var programFull: String {
        ([executable] + args.dropFirst()).joined(separator: " ")
    }

    var programShort: String {
        func base(_ s: String) -> String { s.contains("/") ? (s as NSString).lastPathComponent : s }
        let s = ([base(executable)] + args.dropFirst().map(base)).joined(separator: " ")
            .trimmingCharacters(in: .whitespaces)
        if s.isEmpty { return "—" }
        return s.count > 60 ? String(s.prefix(57)) + "…" : s
    }

    var searchText: String {
        var t = label + " " + path.path + " " + programFull
        if let p = plist { t += " " + String(describing: p) }
        return t.lowercased()
    }
}

struct AdminRequest: Identifiable {
    let id = UUID()
    var title: String
    var message: String
    var commands: [String]
}

struct Toast: Identifiable, Equatable {
    let id = UUID()
    var text: String
    var isError: Bool
}

// MARK: - plist 數值輔助

func isBoolNumber(_ v: Any?) -> Bool {
    guard let n = v as? NSNumber else { return false }
    return CFGetTypeID(n) == CFBooleanGetTypeID()
}

func intVal(_ v: Any?) -> Int? {
    if v == nil || isBoolNumber(v) { return nil }
    if let i = v as? Int { return i }
    return (v as? NSNumber)?.intValue
}

func boolVal(_ v: Any?) -> Bool {
    if let b = v as? Bool { return b }
    return (v as? NSNumber)?.boolValue ?? false
}

let EXIT_TEXT: [Int: String] = [
    0: "正常結束",
    1: "一般錯誤：程式本身回報錯誤，請看錯誤日誌",
    2: "參數或用法錯誤",
    78: "EX_CONFIG：常見於找不到執行檔、路徑錯誤或權限不足",
    126: "找到檔案但無法執行（權限）",
    127: "找不到指令",
    -9: "被 SIGKILL 強制終止",
    -15: "被 SIGTERM 終止（例如手動停止）",
    -6: "SIGABRT 異常中止",
    -11: "SIGSEGV 程式當掉",
]

enum AppSection: String, Hashable, CaseIterable {
    case mine, system, upcoming, help
}

struct SystemInfo {
    var macOS = ""
    var user = NSUserName()
    var uid = Int(USER_UID)
    var home = HOME.path
    var pmset = ""
    var pythons: [String] = []

    static func load() -> SystemInfo {
        var s = SystemInfo()
        let v = ProcessInfo.processInfo.operatingSystemVersion
        s.macOS = "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)"
        s.pmset = Shell.run("/usr/bin/pmset", ["-g", "sched"]).text
        var seen = Set<String>()
        for c in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        where FileManager.default.isExecutableFile(atPath: c) && !seen.contains(c) {
            seen.insert(c)
            s.pythons.append(c)
        }
        return s
    }
}

/// 新版 SDK 的 `@State` 是巨集，但 Xcode 命令列工具沒有附 SwiftUIMacros 外掛。
/// 透過型別別名直接使用 SwiftUI 原本的 State 屬性包裝器，讓只裝命令列工具的 Mac 也能編譯。
typealias StateVar = SwiftUI.State
