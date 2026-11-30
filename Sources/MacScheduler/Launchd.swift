import Foundation

enum JobAction: String, CaseIterable {
    case load, unload, reload, start, restart, stop, enable, disable, delete

    var title: String {
        switch self {
        case .load: return "載入"
        case .unload: return "卸載"
        case .reload: return "重新載入"
        case .start: return "立即執行"
        case .restart: return "重新啟動"
        case .stop: return "停止"
        case .enable: return "啟用"
        case .disable: return "停用"
        case .delete: return "刪除"
        }
    }

    var symbol: String {
        switch self {
        case .load: return "play.square"
        case .unload: return "stop.circle"
        case .reload: return "arrow.clockwise"
        case .start: return "play.fill"
        case .restart: return "arrow.triangle.2.circlepath"
        case .stop: return "stop.fill"
        case .enable: return "checkmark.circle"
        case .disable: return "nosign"
        case .delete: return "trash"
        }
    }
}

struct ActionResult {
    var ok: Bool
    var message: String
    var admin: AdminRequest?
}

struct SaveResult {
    var ok: Bool
    var message: String
    var path: URL?
    var admin: AdminRequest?
    var warning = false
}

struct LintItem: Identifiable {
    enum Level: Int { case error = 0, warn, info }
    let id = UUID()
    let level: Level
    let msg: String
}

struct PrintInfo {
    var pid: Int?
    var lastExit: Int?
    var state: String?
    var runs: Int?
}

enum Launchd {
    static let labelPattern = "^[A-Za-z0-9][A-Za-z0-9._-]*$"

    static func isValidLabel(_ s: String) -> Bool {
        s.range(of: labelPattern, options: .regularExpression) != nil
    }

    // MARK: 讀取

    static func lcList() -> [String: (pid: Int?, status: Int?)] {
        let r = Shell.launchctl(["list"])
        var out: [String: (pid: Int?, status: Int?)] = [:]
        for line in r.out.split(separator: "\n") {
            let parts = line.split(separator: "\t", omittingEmptySubsequences: false)
            guard parts.count >= 3, parts[0] != "PID" else { continue }
            out[String(parts[2])] = (Int(parts[0]), Int(parts[1]))
        }
        return out
    }

    static func lcDisabled(_ domain: String) -> [String: Bool] {
        let r = Shell.launchctl(["print-disabled", domain])
        var out: [String: Bool] = [:]
        for m in allMatches("\"([^\"]+)\"\\s*=>\\s*(\\w+)", in: r.out) where m.count == 3 {
            out[m[1]] = (m[2] == "disabled" || m[2] == "true")
        }
        return out
    }

    static func parsePrint(_ out: String) -> PrintInfo {
        var p = PrintInfo()
        p.pid = firstMatch("(?m)^\\s*pid = (\\d+)", in: out).flatMap { Int($0[1]) }
        p.lastExit = firstMatch("last exit code = (-?\\d+)", in: out).flatMap { Int($0[1]) }
        p.state = firstMatch("(?m)^\\s*state = (.+)$", in: out).map { $0[1].trimmingCharacters(in: .whitespaces) }
        p.runs = firstMatch("(?m)^\\s*runs = (\\d+)", in: out).flatMap { Int($0[1]) }
        return p
    }

    static func readPlist(_ url: URL) -> ([String: Any]?, String?) {
        do {
            let data = try Data(contentsOf: url)
            let obj = try PropertyListSerialization.propertyList(from: data, options: [], format: nil)
            guard let d = obj as? [String: Any] else { return (nil, "根節點不是字典") }
            return (d, nil)
        } catch {
            return (nil, "無法解析：\(error.localizedDescription)")
        }
    }

    static func loadJobs(includeApple: Bool) -> [Job] {
        let list = lcList()
        let disGui = lcDisabled("gui/\(USER_UID)")
        let disSys = lcDisabled("system")
        let fm = FileManager.default
        var jobs: [Job] = []
        for scope in Scope.allCases where includeApple || !scope.isApple {
            guard let files = try? fm.contentsOfDirectory(at: scope.dir, includingPropertiesForKeys: [.contentModificationDateKey],
                                                          options: [.skipsHiddenFiles]) else { continue }
            for f in files.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) where f.pathExtension == "plist" {
                jobs.append(makeJob(f, scope: scope, list: list, disGui: disGui, disSys: disSys))
            }
        }
        return jobs
    }

    static func makeJob(_ f: URL, scope: Scope, list: [String: (pid: Int?, status: Int?)],
                        disGui: [String: Bool], disSys: [String: Bool]) -> Job {
        let (d, err) = readPlist(f)
        let mtime = (try? f.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        var j = Job(path: f, scope: scope, label: (d?["Label"] as? String) ?? f.deletingPathExtension().lastPathComponent,
                    plist: d, error: err)
        j.mtime = mtime
        if scope.isDaemon {
            j.disabled = disSys[j.label]
            if !scope.isApple {
                let r = Shell.launchctl(["print", "system/\(j.label)"])
                j.loaded = r.ok
                if r.ok {
                    let p = parsePrint(r.out)
                    j.pid = p.pid
                    j.lastExit = p.lastExit
                }
            }
        } else {
            let info = list[j.label]
            j.loaded = info != nil
            j.pid = info?.pid ?? nil
            j.lastExit = info?.status ?? nil
            j.disabled = disGui[j.label]
        }
        return j
    }

    static func isLoaded(domain: String, label: String) -> Bool {
        if domain.hasPrefix("gui/") { return lcList()[label] != nil }
        return Shell.launchctl(["print", "\(domain)/\(label)"]).ok
    }

    static func printJob(_ job: Job) -> (command: String, text: String, ok: Bool, info: PrintInfo?) {
        let args = ["print", "\(job.scope.domain)/\(job.label)"]
        let r = Shell.launchctl(args)
        return ("launchctl " + args.joined(separator: " "), r.ok ? r.out : r.text, r.ok, r.ok ? parsePrint(r.out) : nil)
    }

    // MARK: 動作

    static func explain(_ msg: String) -> String {
        let low = msg.lowercased()
        var hints: [String] = []
        if low.contains("5: input/output error") {
            hints.append("常見原因：(1) 已經載入過，請先卸載；(2) plist 格式錯誤；(3) 服務被停用，請先按「啟用」；(4) 檔案權限不是 644 或擁有者不是你。")
        }
        if low.contains("operation not permitted") {
            hints.append("權限不足：系統層級需要管理員權限；若是程式存取「文件／桌面／下載」被擋，請到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應程式。")
        }
        if low.contains("could not find service") || low.contains("113:") { hints.append("服務尚未載入，請先「載入」。") }
        if low.contains("service is disabled") || low.contains("119:") { hints.append("服務被停用，請先按「啟用」再載入。") }
        if low.contains("no such process") { hints.append("服務原本就沒有載入。") }
        return msg + (hints.isEmpty ? "" : "\n\n提示：" + hints.joined(separator: "\n提示："))
    }

    static func bootstrapRetry(_ domain: String, _ path: String) -> ShellResult {
        var r = Shell.launchctl(["bootstrap", domain, path])
        if !r.ok {
            Thread.sleep(forTimeInterval: 0.7)
            r = Shell.launchctl(["bootstrap", domain, path])
        }
        return r
    }

    static func stamp() -> String {
        let f = DateFormatter()
        f.dateFormat = "yyyyMMdd-HHmmss"
        return f.string(from: Date())
    }

    static func backup(_ url: URL) {
        let d = BACKUP_DIR.appendingPathComponent("plists")
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        try? FileManager.default.copyItem(at: url, to: d.appendingPathComponent("\(stamp())-\(url.lastPathComponent)"))
    }

    @discardableResult
    static func moveToBackup(_ url: URL) throws -> URL {
        let d = BACKUP_DIR.appendingPathComponent("deleted")
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        let dest = d.appendingPathComponent("\(stamp())-\(url.lastPathComponent)")
        try FileManager.default.moveItem(at: url, to: dest)
        return dest
    }

    static func perform(_ action: JobAction, job: Job) -> ActionResult {
        let dom = job.scope.domain
        let tgt = "\(dom)/\(job.label)"
        let path = job.path.path
        if (action == .load || action == .reload) && job.plist == nil {
            return ActionResult(ok: false, message: "plist 無法解析，請先修正格式")
        }
        var steps: [([String], Bool)]
        switch action {
        case .load: steps = [(["bootstrap", dom, path], false)]
        case .unload: steps = [(["bootout", tgt], false)]
        case .reload: steps = [(["bootout", tgt], true), (["bootstrap", dom, path], false)]
        case .start: steps = [(["kickstart", tgt], false)]
        case .restart: steps = [(["kickstart", "-k", tgt], false)]
        case .stop: steps = [(["kill", "SIGTERM", tgt], false)]
        case .enable: steps = [(["enable", tgt], false)]
        case .disable: steps = [(["disable", tgt], false)]
        case .delete: steps = [(["bootout", tgt], true)]
        }
        if action == .delete && job.scope.isApple {
            return ActionResult(ok: false, message: "Apple 系統項目受 SIP 保護，無法刪除")
        }
        let needRoot = (job.scope.isDaemon && geteuid() != 0) || (action == .delete && !job.scope.writable)
        if needRoot {
            var cmds = steps.map { (a, ign) in
                "/bin/launchctl " + a.map(shq).joined(separator: " ") + (ign ? " 2>/dev/null || true" : "")
            }
            if action == .delete {
                let dd = BACKUP_DIR.appendingPathComponent("deleted").path
                cmds.append("mkdir -p \(shq(dd)) && mv \(shq(path)) \(shq(dd + "/" + stamp() + "-" + job.path.lastPathComponent))")
            }
            return ActionResult(ok: false, message: "「\(job.label)」是系統層級項目，\(action.title)需要管理員權限。",
                                admin: AdminRequest(title: action.title, message: "「\(job.label)」是系統層級項目，\(action.title)需要管理員權限。", commands: cmds))
        }
        for (a, ign) in steps {
            let r = a.first == "bootstrap" ? bootstrapRetry(a[1], a[2]) : Shell.launchctl(a)
            if !r.ok && !ign {
                return ActionResult(ok: false, message: explain(r.text.isEmpty ? "exit \(r.code)" : r.text))
            }
        }
        if action == .delete {
            do {
                let dest = try moveToBackup(job.path)
                return ActionResult(ok: true, message: "已移到 \(dest.path)")
            } catch {
                return ActionResult(ok: false, message: "卸載成功，但無法移動檔案：\(error.localizedDescription)")
            }
        }
        return ActionResult(ok: true, message: "")
    }

    // MARK: 儲存

    static func save(_ dictIn: [String: Any], original: Job?, scope: Scope, reload: Bool) -> SaveResult {
        var d = dictIn
        let label = ((d["Label"] as? String) ?? "").trimmingCharacters(in: .whitespaces)
        guard isValidLabel(label) else {
            return SaveResult(ok: false, message: "Label 不合法：只能使用英數字、點、底線、減號，且不可空白")
        }
        d["Label"] = label
        if scope.isApple {
            return SaveResult(ok: false, message: "Apple 系統目錄受 SIP 保護，無法修改。可以用「複製為新排程」建立自己的版本。")
        }
        let data: Data
        do {
            data = try PropertyListSerialization.data(fromPropertyList: d, format: .xml, options: 0)
        } catch {
            return SaveResult(ok: false, message: "無法轉成 plist：\(error.localizedDescription)")
        }
        let fm = FileManager.default
        let target = scope.dir.appendingPathComponent("\(label).plist")
        let dom = scope.domain
        let wasLoaded = original.map { isLoaded(domain: dom, label: $0.label) } ?? false
        let same = original?.path.standardizedFileURL.path == target.standardizedFileURL.path
        if !same && fm.fileExists(atPath: target.path) {
            return SaveResult(ok: false, message: "已經有同名檔案 \(target.lastPathComponent)，請換一個 Label")
        }

        if !scope.writable {
            let tmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("macsched-\(label).plist")
            do { try data.write(to: tmp) } catch {
                return SaveResult(ok: false, message: "無法寫入暫存檔：\(error.localizedDescription)")
            }
            var cmds: [String] = []
            if wasLoaded && reload, let o = original { cmds.append("/bin/launchctl bootout \(dom)/\(o.label) 2>/dev/null || true") }
            cmds += ["cp \(shq(tmp.path)) \(shq(target.path))", "chown root:wheel \(shq(target.path))", "chmod 644 \(shq(target.path))"]
            if let o = original, !same { cmds.append("rm \(shq(o.path.path))") }
            if reload { cmds.append("/bin/launchctl bootstrap \(dom) \(shq(target.path))") }
            let msg = "「\(scope.name)」需要管理員權限才能寫入。"
            return SaveResult(ok: false, message: msg, admin: AdminRequest(title: "儲存", message: msg, commands: cmds))
        }

        if wasLoaded && reload, let o = original { _ = Shell.launchctl(["bootout", "\(dom)/\(o.label)"]) }
        if let o = original { backup(o.path) }
        for k in ["StandardOutPath", "StandardErrorPath"] {
            if let p = d[k] as? String, p.hasPrefix("/") {
                let par = URL(fileURLWithPath: p).deletingLastPathComponent()
                if !fm.fileExists(atPath: par.path) && par.path.hasPrefix(HOME.path + "/") {
                    try? fm.createDirectory(at: par, withIntermediateDirectories: true)
                }
            }
        }
        do {
            try fm.createDirectory(at: scope.dir, withIntermediateDirectories: true)
            try data.write(to: target, options: .atomic)
            try fm.setAttributes([.posixPermissions: 0o644], ofItemAtPath: target.path)
        } catch {
            return SaveResult(ok: false, message: "寫入失敗：\(error.localizedDescription)")
        }
        if let o = original, !same, fm.fileExists(atPath: o.path.path) { _ = try? moveToBackup(o.path) }
        if reload {
            let r = bootstrapRetry(dom, target.path)
            if !r.ok {
                return SaveResult(ok: true, message: "已儲存，但載入失敗：\n" + explain(r.text), path: target, warning: true)
            }
            return SaveResult(ok: true, message: "已儲存並載入", path: target)
        }
        return SaveResult(ok: true, message: "已儲存", path: target)
    }

    // MARK: 設定檢查

    static let triggerKeys = ["RunAtLoad", "StartInterval", "StartCalendarInterval", "KeepAlive", "WatchPaths", "QueueDirectories", "StartOnMount"]
    static let scriptExt = [".py", ".sh", ".zsh", ".bash", ".js", ".mjs", ".rb", ".pl", ".php", ".command"]
    static let calRange: [String: ClosedRange<Int>] = ["Minute": 0...59, "Hour": 0...23, "Day": 1...31, "Weekday": 0...7, "Month": 1...12]

    static func lint(_ d: [String: Any], scope: Scope, path: URL?) -> [LintItem] {
        var w: [LintItem] = []
        func add(_ l: LintItem.Level, _ m: String) { w.append(LintItem(level: l, msg: m)) }
        let fm = FileManager.default
        let home = HOME.path

        let label = d["Label"] as? String ?? ""
        if label.isEmpty { add(.error, "缺少 Label（唯一識別名稱）") }
        else if !isValidLabel(label) { add(.error, "Label 只能包含英數字、點、底線、減號") }

        let prog = d["Program"] as? String
        var args = d["ProgramArguments"] as? [String]
        if d["ProgramArguments"] != nil && args == nil { add(.error, "ProgramArguments 必須是字串陣列"); args = nil }
        if (prog ?? "").isEmpty && (args ?? []).isEmpty { add(.error, "需要 Program 或 ProgramArguments（要執行的程式）") }
        let exe = (prog?.isEmpty == false ? prog : nil) ?? args?.first

        func chk(_ p: String, _ what: String, exec: Bool = false, mustExist: Bool = true, isDir: Bool = false) {
            if p.isEmpty { return }
            if p.hasPrefix("~") || p.contains("$HOME") || p.contains("${HOME}") {
                add(.error, "\(what)用了 ~ 或 $HOME，launchd 不會展開，請改成絕對路徑：\(home)/…")
            } else if !p.hasPrefix("/") {
                add(.warn, "\(what)不是絕對路徑：「\(p)」（launchd 的 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin）")
            } else if mustExist && !fm.fileExists(atPath: p) {
                add(.warn, "\(what)不存在：\(p)")
            } else if isDir {
                var dir: ObjCBool = false
                if fm.fileExists(atPath: p, isDirectory: &dir), !dir.boolValue { add(.warn, "\(what)不是資料夾：\(p)") }
            } else if exec && !fm.isExecutableFile(atPath: p) {
                add(.warn, "\(what)沒有執行權限：\(p)（請 chmod +x）")
            }
        }

        if let exe {
            chk(exe, "執行檔", exec: true)
            if exe == "/usr/bin/python3" || exe == "python3" {
                add(.info, "/usr/bin/python3 是 Apple 內建的 Python，看不到 Homebrew 或 venv 裝的套件；若專案有虛擬環境，建議改用 …/.venv/bin/python")
            }
            let base = (exe as NSString).lastPathComponent
            if ["bash", "zsh", "sh"].contains(base), let a = args, a.count > 2, a[1] == "-c" {
                add(.info, "用 shell -c 執行時不會讀取 .zshrc／.zprofile；若需要 Homebrew 的 PATH，可改用 -lc 或設定環境變數 PATH")
            }
        }
        for a in (args ?? []).dropFirst() where scriptExt.contains(where: { a.lowercased().hasSuffix($0) }) && (a.contains("/") || a.hasPrefix("~")) {
            chk(a, "腳本")
        }
        if let wd = d["WorkingDirectory"] as? String { chk(wd, "工作目錄", isDir: true) }
        for (k, nm) in [("StandardOutPath", "標準輸出日誌"), ("StandardErrorPath", "錯誤輸出日誌")] {
            guard let p = d[k] as? String, !p.isEmpty else { continue }
            chk(p, nm, mustExist: false)
            if p.hasPrefix("/") {
                let par = (p as NSString).deletingLastPathComponent
                if !fm.fileExists(atPath: par) {
                    if par.hasPrefix(home + "/") { add(.info, "\(nm)的資料夾不存在，儲存時會自動建立：\(par)") }
                    else { add(.warn, "\(nm)的資料夾不存在，launchd 不會自動建立：\(par)") }
                }
            }
        }
        if d["StandardOutPath"] == nil && d["StandardErrorPath"] == nil {
            add(.info, "建議設定 StandardOutPath／StandardErrorPath，否則看不到程式的輸出與錯誤訊息")
        }
        let hasTrigger = triggerKeys.contains { k in
            guard let v = d[k] else { return false }
            if let a = v as? [Any] { return !a.isEmpty }
            if v is [String: Any] { return true }
            if isBoolNumber(v) { return boolVal(v) }
            return true
        }
        if !hasTrigger { add(.info, "沒有任何觸發條件，只會在手動按「立即執行」時跑") }

        if let si = d["StartInterval"] {
            if let s = intVal(si), s > 0 {
                if s < 10 { add(.warn, "StartInterval 小於 10 秒；launchd 預設最少間隔 10 秒（ThrottleInterval）") }
            } else { add(.error, "StartInterval 必須是正整數（秒）") }
        }
        if let cal = d["StartCalendarInterval"] {
            let entries: [Any] = (cal as? [Any]) ?? [cal]
            for (i, e) in entries.enumerated() {
                guard let ed = e as? [String: Any] else { add(.error, "StartCalendarInterval 第 \(i + 1) 筆不是字典"); continue }
                if ed.isEmpty { add(.warn, "StartCalendarInterval 第 \(i + 1) 筆沒有任何欄位，等於每分鐘執行") }
                for (k, v) in ed {
                    guard let r = calRange[k] else { add(.error, "StartCalendarInterval 第 \(i + 1) 筆有不支援的欄位：\(k)"); continue }
                    if let n = intVal(v), r.contains(n) { continue }
                    add(.error, "StartCalendarInterval 第 \(i + 1) 筆 \(k)=\(v) 超出範圍 \(r.lowerBound)-\(r.upperBound)")
                }
            }
            add(.info, "Mac 睡眠時錯過的定時排程，會在喚醒後補跑一次（多次會合併）；若需準時執行，可以在「系統與說明」設定定時喚醒")
        }
        if let ka = d["KeepAlive"], isBoolNumber(ka), boolVal(ka) {
            if d["StartCalendarInterval"] != nil || d["StartInterval"] != nil {
                add(.warn, "KeepAlive=true 會讓程式一結束就被重啟，定時／間隔設定就沒有意義")
            }
            if d["ThrottleInterval"] == nil { add(.info, "常駐程式若一啟動就結束，launchd 會每 10 秒重啟一次；可以調整 ThrottleInterval") }
        }
        if !scope.isDaemon && d["UserName"] != nil { add(.warn, "UserName 只對 LaunchDaemon 有效，Agent 會忽略") }
        if d["EnvironmentVariables"] != nil && !(d["EnvironmentVariables"] is [String: Any]) { add(.error, "EnvironmentVariables 必須是字典") }
        let blob = String(describing: d)
        let prot = ["\(home)/Documents", "\(home)/Desktop", "\(home)/Downloads", "/Volumes/"]
        if prot.contains(where: { blob.contains($0) }) {
            add(.info, "程式會存取「文件／桌面／下載」或外接磁碟，可能被 macOS 隱私權保護擋下（Operation not permitted）。若發生，請到「系統設定 › 隱私權與安全性 › 完整磁碟取用權限」加入對應程式（例如 python3）")
        }
        if let path, !label.isEmpty, path.deletingPathExtension().lastPathComponent != label {
            add(.info, "檔名（\(path.lastPathComponent)）和 Label 不同；儲存時會改名為 \(label).plist")
        }
        return w.sorted { $0.level.rawValue < $1.level.rawValue }
    }

    // MARK: 日誌

    static func tail(_ path: String, lines: Int) -> (text: String?, error: String?, size: Int, mtime: Date?) {
        let fm = FileManager.default
        guard fm.fileExists(atPath: path) else { return (nil, "檔案不存在（程式可能還沒執行過）：\(path)", 0, nil) }
        guard let fh = FileHandle(forReadingAtPath: path) else { return (nil, "無法讀取：\(path)", 0, nil) }
        defer { try? fh.close() }
        let attrs = try? fm.attributesOfItem(atPath: path)
        let size = (attrs?[.size] as? NSNumber)?.intValue ?? 0
        let mtime = attrs?[.modificationDate] as? Date
        let start = max(0, size - 512 * 1024)
        try? fh.seek(toOffset: UInt64(start))
        let data = (try? fh.readToEnd()) ?? Data()
        let all = String(decoding: data, as: UTF8.self).components(separatedBy: "\n")
        let text = all.suffix(lines).joined(separator: "\n")
        return (text, nil, size, mtime)
    }
}
