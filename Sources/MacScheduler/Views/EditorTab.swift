import SwiftUI

// MARK: - 簡易模式：觸發方式

enum WhenKind: String, CaseIterable, Identifiable {
    case daily = "每天"
    case weekdays = "平日（週一～五）"
    case weekly = "每週一次"
    case monthly = "每月一次"
    case interval = "每隔一段時間"
    case login = "登入時執行一次"
    case always = "一直執行（當掉自動重啟）"
    case watch = "資料夾有變動時"
    case manual = "只手動執行"
    case custom = "自訂（多個條件）"
    var id: String { rawValue }
}

extension JobDraft {
    private var noExtraTriggers: Bool {
        !startOnMount && JobDraft.lines(queueDirs).isEmpty
    }

    var whenKind: WhenKind {
        let cal = calendar
        let others = intervalValue == nil && !runAtLoad && kaMode == .none && JobDraft.lines(watchPaths).isEmpty && noExtraTriggers
        if cal.isEmpty {
            if intervalValue != nil && !runAtLoad && kaMode == .none && JobDraft.lines(watchPaths).isEmpty && noExtraTriggers { return .interval }
            if kaMode != .none && intervalValue == nil && JobDraft.lines(watchPaths).isEmpty && noExtraTriggers { return .always }
            if JobDraft.lines(watchPaths).count == 1 && intervalValue == nil && !runAtLoad && kaMode == .none && noExtraTriggers { return .watch }
            if runAtLoad && intervalValue == nil && kaMode == .none && JobDraft.lines(watchPaths).isEmpty && noExtraTriggers { return .login }
            if others { return .manual }
            return .custom
        }
        guard others, cal.allSatisfy({ $0.hour != nil && $0.minute != nil && $0.month == nil }) else { return .custom }
        let h = cal[0].hour, m = cal[0].minute
        guard cal.allSatisfy({ $0.hour == h && $0.minute == m }) else { return .custom }
        if cal.count == 1 {
            let e = cal[0]
            if e.day == nil && e.weekday == nil { return .daily }
            if e.day == nil && e.weekday != nil { return .weekly }
            if e.day != nil && e.weekday == nil { return .monthly }
            return .custom
        }
        if cal.count == 5 && cal.allSatisfy({ $0.day == nil }) && cal.compactMap({ $0.weekday }).sorted() == [1, 2, 3, 4, 5] {
            return .weekdays
        }
        return .custom
    }

    mutating func setWhen(_ k: WhenKind) {
        guard k != .custom, k != whenKind else { return }
        let h = calendar.first?.hour ?? 9, m = calendar.first?.minute ?? 0
        let wd = calendar.first?.weekday ?? 1, day = calendar.first?.day ?? 1
        calendar = []
        intervalValue = nil
        runAtLoad = false
        kaMode = .none
        watchPaths = ""
        queueDirs = ""
        startOnMount = false
        switch k {
        case .daily: calendar = [CalEntry(hour: h, minute: m)]
        case .weekdays: calendar = (1...5).map { CalEntry(weekday: $0, hour: h, minute: m) }
        case .weekly: calendar = [CalEntry(weekday: wd, hour: h, minute: m)]
        case .monthly: calendar = [CalEntry(day: day, hour: h, minute: m)]
        case .interval: intervalValue = 30; intervalUnit = 60
        case .login: runAtLoad = true
        case .always: runAtLoad = true; kaMode = .conditional; kaSuccessfulExit = .no; kaCrashed = .unset; if throttle == nil { throttle = 30 }
        case .watch: watchPaths = "\(HOME.path)/Downloads"
        case .manual, .custom: break
        }
    }

    var time: Date {
        get {
            let e = calendar.first
            return Calendar.current.date(bySettingHour: e?.hour ?? 9, minute: e?.minute ?? 0, second: 0, of: Date()) ?? Date()
        }
        set {
            let c = Calendar.current.dateComponents([.hour, .minute], from: newValue)
            for i in calendar.indices {
                calendar[i].hour = c.hour
                calendar[i].minute = c.minute
            }
        }
    }

    var weekday: Int {
        get { calendar.first?.weekday ?? 1 }
        set { if !calendar.isEmpty { calendar[0].weekday = newValue } }
    }

    var monthDay: Int {
        get { calendar.first?.day ?? 1 }
        set { if !calendar.isEmpty { calendar[0].day = newValue } }
    }

    var watchPath: String {
        get { JobDraft.lines(watchPaths).first ?? "" }
        set { watchPaths = newValue }
    }

    var logsOn: Bool {
        get { !stdout.isEmpty || !stderr.isEmpty }
        set {
            if newValue {
                let name = label.isEmpty ? "com.\(NSUserName().lowercased()).task" : label
                stdout = "\(HOME.path)/Library/Logs/\(name).log"
                stderr = "\(HOME.path)/Library/Logs/\(name).err.log"
            } else {
                stdout = ""
                stderr = ""
            }
        }
    }
}

// MARK: - 簡易模式：要執行什麼

enum RunKind: String, CaseIterable, Identifiable {
    case python = "Python 腳本", shell = "Shell 指令", program = "其他程式"
    var id: String { rawValue }
}

extension JobDraft {
    var argList: [String] { JobDraft.lines(args) }

    var runKind: RunKind {
        let a = argList
        if a.isEmpty { return .python }
        if a.count == 2 && (a[0] as NSString).lastPathComponent.hasPrefix("python") { return .python }
        if a.count == 3 && ["/bin/zsh", "/bin/bash", "/bin/sh"].contains(a[0]) && (a[1] == "-lc" || a[1] == "-c") { return .shell }
        if a.count == 1 && (a[0] as NSString).lastPathComponent.hasPrefix("python") { return .python }
        return .program
    }

    var pythonPath: String {
        get { runKind == .python ? (argList.first ?? "") : "" }
        set { args = [newValue, scriptPath].filter { !$0.isEmpty }.joined(separator: "\n") }
    }

    var scriptPath: String {
        get { runKind == .python && argList.count > 1 ? argList[1] : "" }
        set {
            let py = pythonPath.isEmpty ? "/usr/bin/python3" : pythonPath
            let s = newValue.hasPrefix("~/") ? HOME.path + String(newValue.dropFirst(1)) : newValue
            args = [py, s].filter { !$0.isEmpty }.joined(separator: "\n")
            if !s.isEmpty { workingDirectory = (s as NSString).deletingLastPathComponent }
        }
    }

    var shellCommand: String {
        get { runKind == .shell && argList.count > 2 ? argList[2] : "" }
        set { args = "/bin/zsh\n-lc\n" + newValue.replacingOccurrences(of: "\n", with: " ") }
    }

    mutating func setRunKind(_ k: RunKind, defaultPython: String) {
        guard k != runKind else { return }
        program = ""
        switch k {
        case .python: args = defaultPython
        case .shell: args = "/bin/zsh\n-lc\n"
        case .program: args = ""
        }
    }
}

// MARK: - 編輯器

struct EditorTab: View {
    @Environment(AppStore.self) private var store
    @Binding var draft: JobDraft
    let scope: Scope
    let path: URL?
    let readOnly: Bool
    @StateVar private var showAdvanced = false
    @StateVar private var showXML = false

    var body: some View {
        let lint = Launchd.lint(draft.toDict(), scope: scope, path: path)
        let problems = lint.filter { $0.level != .info }
        Form {
            if readOnly {
                Text("macOS 內建項目無法修改；可以用「更多 › 複製為新排程」建立自己的版本。").foregroundStyle(.secondary)
            }

            Section("名稱") {
                TextField("名稱", text: $draft.label, prompt: Text("com.\(NSUserName().lowercased()).my-task"))
                    .labelsHidden()
                    .font(.system(.body, design: .monospaced))
            }

            Section("要執行什麼？") {
                Picker("類型", selection: Binding(get: { draft.runKind },
                                                  set: { draft.setRunKind($0, defaultPython: store.sysInfo.pythons.first ?? "/usr/bin/python3") })) {
                    ForEach(RunKind.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                switch draft.runKind {
                case .python:
                    LabeledContent("腳本") {
                        PathField(title: "腳本", text: Binding(get: { draft.scriptPath }, set: { v in
                            draft.scriptPath = v
                            if draft.label.isEmpty || draft.label.hasSuffix(".my-task") {
                                let stem = ((v as NSString).lastPathComponent as NSString).deletingPathExtension
                                if !stem.isEmpty { draft.label = "com.\(NSUserName().lowercased()).\(stem.lowercased().replacingOccurrences(of: "_", with: "-"))" }
                            }
                        }), prompt: "選擇 .py 檔案")
                    }
                    LabeledContent("Python") {
                        HStack {
                            PathField(title: "Python", text: Binding(get: { draft.pythonPath }, set: { draft.pythonPath = $0 }), prompt: "/usr/bin/python3")
                            Menu("常用") {
                                ForEach(store.sysInfo.pythons, id: \.self) { p in Button(p) { draft.pythonPath = p } }
                            }
                            .fixedSize()
                        }
                    }
                    Text("專案有虛擬環境時，請選 .venv/bin/python。").font(.caption).foregroundStyle(.secondary)
                case .shell:
                    TextField("指令", text: Binding(get: { draft.shellCommand }, set: { draft.shellCommand = $0 }),
                              prompt: Text("cd ~/Projects/xxx && ./run.sh"), axis: .vertical)
                        .font(.system(.body, design: .monospaced))
                        .lineLimit(1...4)
                    Text("會用 zsh 執行，並讀取 .zprofile（可以用 Homebrew 的指令）。").font(.caption).foregroundStyle(.secondary)
                case .program:
                    TextEditor(text: $draft.args)
                        .font(.system(.body, design: .monospaced))
                        .frame(minHeight: 60)
                    Text("一行一個參數；第一行是程式的完整路徑。").font(.caption).foregroundStyle(.secondary)
                }
            }

            Section("什麼時候執行？") {
                Picker("頻率", selection: Binding(get: { draft.whenKind }, set: { draft.setWhen($0) })) {
                    ForEach(WhenKind.allCases.filter { $0 != .custom || draft.whenKind == .custom }) { Text($0.rawValue).tag($0) }
                }
                switch draft.whenKind {
                case .daily, .weekdays:
                    DatePicker("時間", selection: $draft.time, displayedComponents: .hourAndMinute)
                case .weekly:
                    Picker("星期", selection: $draft.weekday) {
                        ForEach(0...6, id: \.self) { Text("週" + WD[$0]).tag($0) }
                    }
                    DatePicker("時間", selection: $draft.time, displayedComponents: .hourAndMinute)
                case .monthly:
                    Picker("日期", selection: $draft.monthDay) {
                        ForEach(1...31, id: \.self) { Text("\($0) 日").tag($0) }
                    }
                    DatePicker("時間", selection: $draft.time, displayedComponents: .hourAndMinute)
                case .interval:
                    LabeledContent("每") {
                        HStack {
                            TextField("", value: $draft.intervalValue, format: .number).frame(width: 70).labelsHidden()
                            Picker("", selection: $draft.intervalUnit) {
                                Text("秒").tag(1)
                                Text("分鐘").tag(60)
                                Text("小時").tag(3600)
                            }
                            .labelsHidden()
                            .fixedSize()
                        }
                    }
                case .watch:
                    LabeledContent("資料夾") {
                        PathField(title: "資料夾", text: $draft.watchPath, directory: true)
                    }
                case .custom:
                    Text("目前用了較複雜的設定（\(describeSchedule(draft.toDict()).joined(separator: "、"))），請在下方「進階設定」調整。")
                        .font(.callout).foregroundStyle(.secondary)
                case .login, .always, .manual:
                    EmptyView()
                }
                let ns = calRuns(draft.calendar, from: Date(), until: Date().addingTimeInterval(400 * 86400), limit: 3)
                if !ns.isEmpty {
                    Text("接下來：" + ns.map(fmtWhen).joined(separator: "、")).font(.caption).foregroundStyle(.secondary)
                }
            }

            Section {
                Toggle("記錄程式輸出（建議開啟，才看得到錯誤訊息）", isOn: $draft.logsOn)
                if draft.logsOn {
                    Text(draft.stdout.isEmpty ? draft.stderr : draft.stdout)
                        .font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }

            if !problems.isEmpty {
                Section("需要注意") { LintList(items: problems) }
            }

            Section {
                DisclosureGroup("進階設定", isExpanded: $showAdvanced) {
                    AdvancedFields(draft: $draft, scope: scope, lintInfo: lint.filter { $0.level == .info }, showXML: $showXML)
                }
            }
        }
        .formStyle(.grouped)
        .disabled(readOnly)
        .sheet(isPresented: $showXML) {
            XMLSheet(initial: draft.xmlString, readOnly: readOnly) { d in draft = JobDraft(dict: d) }
        }
    }
}

// MARK: - 進階設定

struct AdvancedFields: View {
    @Binding var draft: JobDraft
    let scope: Scope
    let lintInfo: [LintItem]
    @Binding var showXML: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            group("程式") {
                LabeledContent("工作目錄") {
                    PathField(title: "WorkingDirectory", text: $draft.workingDirectory, prompt: "\(HOME.path)/Projects/xxx", directory: true)
                }
                LabeledContent("所有參數") {
                    TextEditor(text: $draft.args).font(.system(.callout, design: .monospaced)).frame(minHeight: 50)
                }
                LabeledContent("執行檔 Program") { TextField("", text: $draft.program, prompt: Text("通常留空")).labelsHidden() }
                LabeledContent("環境變數") {
                    TextEditor(text: $draft.env).font(.system(.callout, design: .monospaced)).frame(minHeight: 40)
                }
                Text("環境變數每行 KEY=VALUE。launchd 預設 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin。").font(.caption).foregroundStyle(.secondary)
            }
            group("觸發條件（可以同時設定多個）") {
                LabeledContent("定時") { CalendarEditor(entries: $draft.calendar) }
                LabeledContent("固定間隔（秒）") {
                    TextField("", value: Binding(get: { draft.intervalValue.map { $0 * draft.intervalUnit } },
                                                 set: { draft.intervalValue = $0; draft.intervalUnit = 1 }),
                              format: .number, prompt: Text("不設定")).labelsHidden().frame(width: 120)
                }
                Toggle("載入時執行一次（RunAtLoad）", isOn: $draft.runAtLoad)
                Picker("常駐（KeepAlive）", selection: $draft.kaMode) {
                    ForEach(KAMode.allCases) { Text($0.title).tag($0) }
                }
                if draft.kaMode == .conditional {
                    Picker("結束狀態", selection: $draft.kaSuccessfulExit) {
                        Text("（不設定）").tag(Tri.unset)
                        Text("正常結束後重啟").tag(Tri.yes)
                        Text("異常結束才重啟").tag(Tri.no)
                    }
                    Picker("當掉時", selection: $draft.kaCrashed) {
                        Text("（不設定）").tag(Tri.unset)
                        Text("當掉才重啟").tag(Tri.yes)
                        Text("沒當掉才重啟").tag(Tri.no)
                    }
                }
                LabeledContent("監看路徑") {
                    TextEditor(text: $draft.watchPaths).font(.system(.callout, design: .monospaced)).frame(minHeight: 36)
                }
                LabeledContent("佇列資料夾") {
                    TextEditor(text: $draft.queueDirs).font(.system(.callout, design: .monospaced)).frame(minHeight: 36)
                }
                Toggle("有磁碟掛載時執行（StartOnMount）", isOn: $draft.startOnMount)
            }
            group("輸出") {
                LabeledContent("標準輸出") { PathField(title: "StandardOutPath", text: $draft.stdout, saveFile: true) }
                LabeledContent("錯誤輸出") { PathField(title: "StandardErrorPath", text: $draft.stderr, saveFile: true) }
                LabeledContent("標準輸入") { PathField(title: "StandardInPath", text: $draft.stdin) }
            }
            group("資源與行為") {
                num("最短重啟間隔（秒）", $draft.throttle, "10")
                num("結束等待時間（秒）", $draft.exitTimeout, "20")
                num("優先權 Nice（-20～20）", $draft.nice, "0")
                num("Umask（十進位）", $draft.umask, "18")
                Picker("程序類型", selection: $draft.processType) {
                    Text("（不設定）").tag("")
                    ForEach(["Background", "Standard", "Adaptive", "Interactive"], id: \.self) { Text($0).tag($0) }
                }
                Picker("限定工作階段", selection: $draft.limitSession) {
                    Text("（不設定）").tag("")
                    ForEach(["Aqua", "Background", "LoginWindow", "StandardIO", "System"], id: \.self) { Text($0).tag($0) }
                }
                Toggle("低優先權 I/O", isOn: $draft.lowIO)
                Toggle("背景時低優先權 I/O", isOn: $draft.lowBgIO)
                Toggle("結束時保留子程序（AbandonProcessGroup）", isOn: $draft.abandon)
                Toggle("在 plist 內標記停用（Disabled）", isOn: $draft.disabled)
                if scope.isDaemon {
                    LabeledContent("執行身分") { TextField("", text: $draft.userName, prompt: Text("root")).labelsHidden() }
                    LabeledContent("群組") { TextField("", text: $draft.groupName, prompt: Text("wheel")).labelsHidden() }
                    Toggle("InitGroups", isOn: $draft.initGroups)
                }
            }
            if !draft.extra.isEmpty {
                group("其他鍵（原樣保留）") {
                    Text(draft.extra.keys.sorted().joined(separator: "、")).font(.caption.monospaced()).foregroundStyle(.secondary)
                }
            }
            if !lintInfo.isEmpty {
                group("提示") { LintList(items: lintInfo) }
            }
            Button("編輯 XML 原始內容…") { showXML = true }
        }
        .padding(.top, 8)
    }

    func group<V: View>(_ title: String, @ViewBuilder _ v: () -> V) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
            v()
        }
    }

    func num(_ title: String, _ b: Binding<Int?>, _ prompt: String) -> some View {
        LabeledContent(title) {
            TextField("", value: b, format: .number, prompt: Text(prompt)).labelsHidden().frame(width: 100)
        }
    }
}

// MARK: - 多組定時編輯器（進階）

struct CalendarEditor: View {
    @Binding var entries: [CalEntry]

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach($entries) { $e in
                HStack(spacing: 4) {
                    picker($e.month, Array(1...12)) { "\($0)月" }
                    picker($e.day, Array(1...31)) { "\($0)日" }
                    picker($e.weekday, Array(0...6)) { "週" + WD[$0] }
                    picker($e.hour, Array(0...23)) { pad($0) + "時" }
                    picker($e.minute, Array(0...59)) { pad($0) + "分" }
                    Button {
                        entries.removeAll { $0.id == e.id }
                    } label: { Image(systemName: "minus.circle.fill").foregroundStyle(.red) }
                        .buttonStyle(.borderless)
                }
            }
            Button("＋ 新增一組時間") {
                entries.append(CalEntry(hour: entries.first?.hour ?? 9, minute: entries.first?.minute ?? 0))
            }
            .controlSize(.small)
            if !entries.isEmpty {
                Text(describeCal(entries).joined(separator: "；") + "。「不限」代表任意值。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    func picker(_ b: Binding<Int?>, _ vals: [Int], _ lab: @escaping (Int) -> String) -> some View {
        Picker("", selection: b) {
            Text("不限").tag(Int?.none)
            ForEach(vals, id: \.self) { v in Text(lab(v)).tag(Int?.some(v)) }
        }
        .labelsHidden()
        .frame(width: 74)
    }
}
