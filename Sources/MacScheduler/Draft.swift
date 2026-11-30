import Foundation

enum Tri: String, CaseIterable, Identifiable {
    case unset, yes, no
    var id: String { rawValue }
    var bool: Bool? { self == .unset ? nil : self == .yes }
    init(_ b: Bool?) { self = b == nil ? .unset : (b! ? .yes : .no) }
}

enum KAMode: String, CaseIterable, Identifiable {
    case none, always, conditional
    var id: String { rawValue }
    var title: String {
        switch self {
        case .none: return "不常駐（執行完就結束）"
        case .always: return "永遠常駐（結束就重啟）"
        case .conditional: return "依條件常駐…"
        }
    }
}

/// 編輯器使用的可繫結資料；未知的鍵會保留在 extra，儲存時原樣寫回。
struct JobDraft {
    var label = ""
    var args = ""
    var program = ""
    var workingDirectory = ""
    var runAtLoad = false
    var calendar: [CalEntry] = []
    var intervalValue: Int?
    var intervalUnit = 60
    var kaMode: KAMode = .none
    var kaSuccessfulExit: Tri = .unset
    var kaCrashed: Tri = .unset
    var kaPathState = ""
    var kaOtherJob = ""
    var watchPaths = ""
    var queueDirs = ""
    var startOnMount = false
    var stdout = ""
    var stderr = ""
    var stdin = ""
    var env = ""
    var umask: Int?
    var throttle: Int?
    var exitTimeout: Int?
    var nice: Int?
    var processType = ""
    var limitSession = ""
    var lowIO = false
    var lowBgIO = false
    var abandon = false
    var disabled = false
    var userName = ""
    var groupName = ""
    var initGroups = false
    var extra: [String: Any] = [:]

    static let known: Set<String> = [
        "Label", "Program", "ProgramArguments", "WorkingDirectory", "RunAtLoad", "StartInterval", "StartCalendarInterval",
        "WatchPaths", "QueueDirectories", "StartOnMount", "KeepAlive", "StandardOutPath", "StandardErrorPath", "StandardInPath",
        "EnvironmentVariables", "Umask", "Disabled", "ThrottleInterval", "ExitTimeOut", "Nice", "ProcessType",
        "LowPriorityIO", "LowPriorityBackgroundIO", "AbandonProcessGroup", "LimitLoadToSessionType", "UserName", "GroupName", "InitGroups",
    ]

    init() {}

    init(dict d: [String: Any]) {
        label = d["Label"] as? String ?? ""
        args = (d["ProgramArguments"] as? [String] ?? []).joined(separator: "\n")
        program = d["Program"] as? String ?? ""
        workingDirectory = d["WorkingDirectory"] as? String ?? ""
        runAtLoad = boolVal(d["RunAtLoad"])
        calendar = calEntries(d)
        if let s = intVal(d["StartInterval"]), s > 0 {
            if s % 3600 == 0 { intervalValue = s / 3600; intervalUnit = 3600 }
            else if s % 60 == 0 { intervalValue = s / 60; intervalUnit = 60 }
            else { intervalValue = s; intervalUnit = 1 }
        }
        if let ka = d["KeepAlive"] as? [String: Any] {
            kaMode = .conditional
            kaSuccessfulExit = Tri(ka["SuccessfulExit"].map { boolVal($0) })
            kaCrashed = Tri(ka["Crashed"].map { boolVal($0) })
            kaPathState = JobDraft.kvText(ka["PathState"] as? [String: Any])
            kaOtherJob = JobDraft.kvText(ka["OtherJobEnabled"] as? [String: Any])
        } else if let ka = d["KeepAlive"], boolVal(ka) {
            kaMode = .always
        }
        watchPaths = (d["WatchPaths"] as? [String] ?? []).joined(separator: "\n")
        queueDirs = (d["QueueDirectories"] as? [String] ?? []).joined(separator: "\n")
        startOnMount = boolVal(d["StartOnMount"])
        stdout = d["StandardOutPath"] as? String ?? ""
        stderr = d["StandardErrorPath"] as? String ?? ""
        stdin = d["StandardInPath"] as? String ?? ""
        env = JobDraft.kvText(d["EnvironmentVariables"] as? [String: Any])
        umask = intVal(d["Umask"])
        throttle = intVal(d["ThrottleInterval"])
        exitTimeout = intVal(d["ExitTimeOut"])
        nice = intVal(d["Nice"])
        processType = d["ProcessType"] as? String ?? ""
        limitSession = d["LimitLoadToSessionType"] as? String ?? ""
        lowIO = boolVal(d["LowPriorityIO"])
        lowBgIO = boolVal(d["LowPriorityBackgroundIO"])
        abandon = boolVal(d["AbandonProcessGroup"])
        disabled = boolVal(d["Disabled"])
        userName = d["UserName"] as? String ?? ""
        groupName = d["GroupName"] as? String ?? ""
        initGroups = boolVal(d["InitGroups"])
        extra = d.filter { !JobDraft.known.contains($0.key) }
        // 不認得型別的 KeepAlive／LimitLoadToSessionType（例如陣列）放回 extra，避免遺失
        if let s = d["LimitLoadToSessionType"], !(s is String) { extra["LimitLoadToSessionType"] = s }
    }

    static func kvText(_ d: [String: Any]?) -> String {
        guard let d else { return "" }
        return d.keys.sorted().map { k in
            let v = d[k]!
            if isBoolNumber(v) { return "\(k)=\(boolVal(v) ? "true" : "false")" }
            return "\(k)=\(v)"
        }.joined(separator: "\n")
    }

    static func lines(_ s: String) -> [String] {
        s.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }

    static func kv(_ s: String, bool: Bool = false) -> [String: Any] {
        var o: [String: Any] = [:]
        for line in s.split(separator: "\n") {
            guard let eq = line.firstIndex(of: "=") else { continue }
            let k = line[..<eq].trimmingCharacters(in: .whitespaces)
            let v = line[line.index(after: eq)...].trimmingCharacters(in: .whitespaces)
            if k.isEmpty { continue }
            o[k] = bool ? (["true", "1", "yes", "是"].contains(v.lowercased()) as Any) : (v as Any)
        }
        return o
    }

    func toDict() -> [String: Any] {
        var d = extra
        func set(_ k: String, _ v: String) { if !v.trimmingCharacters(in: .whitespaces).isEmpty { d[k] = v.trimmingCharacters(in: .whitespaces) } }
        func setB(_ k: String, _ v: Bool) { if v { d[k] = true } }
        func setI(_ k: String, _ v: Int?) { if let v { d[k] = v } }
        set("Label", label)
        let a = JobDraft.lines(args)
        if !a.isEmpty { d["ProgramArguments"] = a }
        set("Program", program)
        set("WorkingDirectory", workingDirectory)
        setB("RunAtLoad", runAtLoad)
        if calendar.count == 1 { d["StartCalendarInterval"] = calendar[0].dict }
        else if calendar.count > 1 { d["StartCalendarInterval"] = calendar.map { $0.dict } }
        if let v = intervalValue, v > 0 { d["StartInterval"] = v * intervalUnit }
        switch kaMode {
        case .none: break
        case .always: d["KeepAlive"] = true
        case .conditional:
            var o: [String: Any] = [:]
            if let b = kaSuccessfulExit.bool { o["SuccessfulExit"] = b }
            if let b = kaCrashed.bool { o["Crashed"] = b }
            let ps = JobDraft.kv(kaPathState, bool: true); if !ps.isEmpty { o["PathState"] = ps }
            let oj = JobDraft.kv(kaOtherJob, bool: true); if !oj.isEmpty { o["OtherJobEnabled"] = oj }
            d["KeepAlive"] = o.isEmpty ? ["SuccessfulExit": false] : o
        }
        let wp = JobDraft.lines(watchPaths); if !wp.isEmpty { d["WatchPaths"] = wp }
        let qd = JobDraft.lines(queueDirs); if !qd.isEmpty { d["QueueDirectories"] = qd }
        setB("StartOnMount", startOnMount)
        set("StandardOutPath", stdout)
        set("StandardErrorPath", stderr)
        set("StandardInPath", stdin)
        let e = JobDraft.kv(env); if !e.isEmpty { d["EnvironmentVariables"] = e }
        setI("Umask", umask)
        setI("ThrottleInterval", throttle)
        setI("ExitTimeOut", exitTimeout)
        setI("Nice", nice)
        set("ProcessType", processType)
        if extra["LimitLoadToSessionType"] == nil { set("LimitLoadToSessionType", limitSession) }
        setB("LowPriorityIO", lowIO)
        setB("LowPriorityBackgroundIO", lowBgIO)
        setB("AbandonProcessGroup", abandon)
        setB("Disabled", disabled)
        set("UserName", userName)
        set("GroupName", groupName)
        setB("InitGroups", initGroups)
        return d
    }

    var xmlString: String { plistXML(toDict()) }
}

func plistXML(_ d: [String: Any]) -> String {
    guard let data = try? PropertyListSerialization.data(fromPropertyList: d, format: .xml, options: 0) else { return "" }
    return String(decoding: data, as: UTF8.self)
}

func parseXML(_ s: String) -> Result<[String: Any], Error> {
    do {
        let obj = try PropertyListSerialization.propertyList(from: Data(s.utf8), options: [], format: nil)
        guard let d = obj as? [String: Any] else { throw NSError(domain: "MacScheduler", code: 1, userInfo: [NSLocalizedDescriptionKey: "plist 根節點必須是字典"]) }
        return .success(d)
    } catch {
        return .failure(error)
    }
}

// MARK: - 範本

struct JobTemplate: Identifiable {
    let id = UUID()
    let title: String
    let desc: String
    let symbol: String
    let make: () -> JobDraft
}

func templates(pythons: [String]) -> [JobTemplate] {
    let u = NSUserName().lowercased().replacingOccurrences(of: " ", with: "-")
    let h = HOME.path
    let py = pythons.first ?? "/usr/bin/python3"
    func base(_ name: String, _ f: (inout JobDraft) -> Void) -> JobDraft {
        var d = JobDraft()
        d.label = "com.\(u).\(name)"
        d.args = "\(py)\n\(h)/Projects/\(name)/main.py"
        d.workingDirectory = "\(h)/Projects/\(name)"
        d.stdout = "\(h)/Library/Logs/com.\(u).\(name).log"
        d.stderr = "\(h)/Library/Logs/com.\(u).\(name).err.log"
        d.env = "PYTHONUNBUFFERED=1"
        f(&d)
        return d
    }
    return [
        JobTemplate(title: "每天定時執行", desc: "例如每天 07:30 產生報告", symbol: "sun.max") {
            base("daily-task") { $0.calendar = [CalEntry(hour: 7, minute: 30)] }
        },
        JobTemplate(title: "平日定時執行", desc: "週一到週五固定時間", symbol: "briefcase") {
            base("weekday-task") { $0.calendar = (1...5).map { CalEntry(weekday: $0, hour: 8, minute: 45) } }
        },
        JobTemplate(title: "每隔一段時間", desc: "例如每 30 分鐘同步一次", symbol: "timer") {
            base("interval-task") { $0.intervalValue = 30; $0.intervalUnit = 60 }
        },
        JobTemplate(title: "登入時執行一次", desc: "開機／登入後自動跑", symbol: "person.crop.circle.badge.checkmark") {
            base("login-task") { $0.runAtLoad = true }
        },
        JobTemplate(title: "常駐服務", desc: "程式結束或當掉就自動重啟", symbol: "infinity") {
            base("service") { $0.runAtLoad = true; $0.kaMode = .conditional; $0.kaSuccessfulExit = .no; $0.throttle = 30 }
        },
        JobTemplate(title: "資料夾有變動時", desc: "監看資料夾，有新檔案就處理", symbol: "folder.badge.gearshape") {
            base("watch-task") { $0.watchPaths = "\(h)/Downloads/Inbox" }
        },
        JobTemplate(title: "每月一次", desc: "每月 1 日 09:00", symbol: "calendar") {
            base("monthly-task") { $0.calendar = [CalEntry(day: 1, hour: 9, minute: 0)] }
        },
        JobTemplate(title: "空白", desc: "從頭自己設定", symbol: "doc") {
            var d = JobDraft(); d.label = "com.\(u).my-task"; return d
        },
    ]
}
